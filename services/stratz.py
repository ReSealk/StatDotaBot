"""Best-effort клиент STRATZ для контрпиков драфта.

Публичный STRATZ API сейчас требует Bearer-токен и, по всей видимости,
перешёл на GraphQL. Поэтому сервис обращается к REST-путям `/heroes/{id}/matchups`
максимально гибко: если токена нет, эндпоинт недоступен или формат ответа
неожиданный — возвращается `None`, а вызывающий код использует OpenDota.
"""

from __future__ import annotations

import logging
from typing import Any

from config import MAX_RETRY_WAIT_SECONDS
from models.opendota import HeroMatchup
from services.http import HttpClient
from services.rate_limiter import RateLimiter
from utils.errors import ExternalAPIError, RateLimitExceeded

logger = logging.getLogger(__name__)

_HERO_ID_KEYS = ("hero_id", "heroId", "heroid", "id")
_GAMES_KEYS = (
    "games_played",
    "game_count",
    "gamesPlayed",
    "gameCount",
    "match_count",
    "matchCount",
    "games",
    "matches",
)
_WINS_KEYS = ("wins", "win_count", "winCount", "win_count_total")


def _first_int(row: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = row.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            try:
                return int(float(value))
            except ValueError:
                continue
    return None


def parse_stratz_matchups(payload: Any) -> list[HeroMatchup] | None:
    """Гибко разбирает ответ STRATZ со статистикой матчапов.

    Поддерживаются список строк, словарь с ключом `matchups`/`data`, а также
    словарь вида `{hero_id: {...}}`. Возвращает `None`, если полезных данных
    нет или формат не распознан.
    """
    rows: list[Any] | None = None
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        for container_key in ("matchups", "data", "result", "results", "heroes"):
            container = payload.get(container_key)
            if isinstance(container, list):
                rows = container
                break
            if isinstance(container, dict):
                payload = container
                break
        if rows is None:
            mapping_rows: list[Any] = []
            for key, value in payload.items():
                if isinstance(value, dict):
                    item = dict(value)
                    if "heroId" not in item and "hero_id" not in item:
                        try:
                            item["hero_id"] = int(key)
                        except (TypeError, ValueError):
                            continue
                    mapping_rows.append(item)
            rows = mapping_rows

    if not rows:
        return None

    parsed: list[HeroMatchup] = []
    seen: set[int] = set()
    for raw_row in rows:
        if not isinstance(raw_row, dict):
            continue
        row = raw_row
        nested_hero = row.get("hero")
        if isinstance(nested_hero, dict):
            merged = dict(row)
            for key, value in nested_hero.items():
                merged.setdefault(key, value)
            if "hero_id" not in merged and "heroId" not in merged and "id" in nested_hero:
                merged["hero_id"] = nested_hero["id"]
            row = merged
        hero_id = _first_int(row, _HERO_ID_KEYS)
        games = _first_int(row, _GAMES_KEYS)
        wins = _first_int(row, _WINS_KEYS)
        if hero_id is None or games is None or games <= 0:
            continue
        if wins is None:
            win_rate = row.get("winRate") or row.get("win_rate")
            if isinstance(win_rate, (int, float)):
                # STRATZ может отдавать долю 0..1 или процент 0..100.
                wins = int(round(games * (win_rate / 100.0 if win_rate > 1 else win_rate)))
            else:
                continue
        if hero_id in seen:
            continue
        seen.add(hero_id)
        parsed.append(
            HeroMatchup(
                hero_id=hero_id,
                games_played=games,
                wins=max(0, min(games, wins)),
            )
        )

    return parsed or None


class StratzService:
    """Опциональный клиент STRATZ (только при наличии STRATZ_TOKEN)."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str | None,
        http: HttpClient | None = None,
        requests_per_minute: int = 60,
        requests_per_day: int = 10000,
        timeout_seconds: float = 10.0,
        max_attempts: int = 2,
        backoff_base: float = 0.5,
        backoff_max: float = 4.0,
    ) -> None:
        self._token = (token or "").strip() or None
        self._owns_http = http is None
        self._warned_disabled = False
        if http is None:
            limiter = RateLimiter(
                "STRATZ",
                requests_per_minute=requests_per_minute,
                requests_per_day=requests_per_day,
                max_wait_seconds=MAX_RETRY_WAIT_SECONDS,
            )
            http = HttpClient(
                base_url=base_url.rstrip("/"),
                service_name="STRATZ",
                limiter=limiter,
                timeout=timeout_seconds,
                max_attempts=max_attempts,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
                default_headers={"Accept": "application/json"},
            )
        self._http = http

    @property
    def enabled(self) -> bool:
        return bool(self._token)

    async def close(self) -> None:
        if self._owns_http:
            await self._http.close()

    async def get_hero_matchups(self, hero_id: int) -> list[HeroMatchup] | None:
        """Возвращает матчапы героя из STRATZ или `None` при любой проблеме."""
        if not self._token:
            if not self._warned_disabled:
                logger.info("STRATZ_TOKEN не задан — драфт использует OpenDota")
                self._warned_disabled = True
            return None
        try:
            payload = await self._http.get_json(
                f"/heroes/{hero_id}/matchups",
                headers={"Authorization": f"Bearer {self._token}"},
            )
        except (ExternalAPIError, RateLimitExceeded) as exc:
            logger.warning(
                "STRATZ недоступен для героя %s (%s) — переключаюсь на OpenDota",
                hero_id,
                exc,
            )
            return None
        except Exception:  # pragma: no cover - лучшая защита от неожиданного формата
            logger.exception("Неожиданная ошибка STRATZ для героя %s", hero_id)
            return None
        parsed = parse_stratz_matchups(payload)
        if parsed is None:
            logger.info(
                "STRATZ не вернул пригодных матчапов для героя %s — использую OpenDota",
                hero_id,
            )
        return parsed
