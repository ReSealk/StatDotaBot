"""Сервис OpenDota: профили, матчи, герои, предметы и кэширование в SQLite."""

from __future__ import annotations

import json
import logging
from typing import Any, TypeVar
from urllib.parse import urlencode

from pydantic import BaseModel, TypeAdapter, ValidationError

from config import (
    CACHE_KEY_HEROES,
    CACHE_KEY_ITEMS,
    CACHE_TTL_CONSTANTS,
    CACHE_TTL_HERO_DURATIONS,
    CACHE_TTL_HERO_MATCHUPS,
    CACHE_TTL_HEROES,
    CACHE_TTL_ITEM_POPULARITY,
    CACHE_TTL_MATCH_DETAIL,
    CACHE_TTL_PLAYER_MATCHES,
    CACHE_TTL_PROFILE,
    CACHE_TTL_SEARCH,
    MAX_RECENT_MATCHES,
    MAX_RETRY_WAIT_SECONDS,
)
from db.repositories.cache import CacheRepository
from models.opendota import (
    ConstantItem,
    Hero,
    HeroDuration,
    HeroMatchup,
    ItemPopularity,
    MatchDetail,
    PlayerMatch,
    PlayerProfile,
    SearchResult,
)
from services.http import HttpClient
from services.rate_limiter import RateLimiter
from utils.errors import ExternalAPIError, NotFoundError

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


class OpenDotaService:
    """Обёртка над публичным API OpenDota.

    Все GET-ответы (кроме ошибок) кэшируются в SQLite с TTL не менее 5 минут.
    Кэш переживает перезапуск бота и снижает расход лимитов 60 req/min и
    2000 req/day без API-ключа.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        cache: CacheRepository,
        http: HttpClient | None = None,
        requests_per_minute: int = 60,
        requests_per_day: int = 2000,
        timeout_seconds: float = 15.0,
        max_attempts: int = 4,
        backoff_base: float = 1.0,
        backoff_max: float = 8.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._cache = cache
        self._owns_http = http is None
        if http is None:
            limiter = RateLimiter(
                "OpenDota",
                requests_per_minute=requests_per_minute,
                requests_per_day=requests_per_day,
                max_wait_seconds=MAX_RETRY_WAIT_SECONDS,
            )
            http = HttpClient(
                base_url=self.base_url,
                service_name="OpenDota",
                limiter=limiter,
                timeout=timeout_seconds,
                max_attempts=max_attempts,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
            )
        self._http = http
        self._list_adapter: TypeAdapter[Any] = TypeAdapter(list[Any])

    async def close(self) -> None:
        if self._owns_http:
            await self._http.close()

    # ------------------------------------------------------------------
    # Кэширующий слой
    # ------------------------------------------------------------------

    def _request_params(self, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        merged: dict[str, Any] = dict(params or {})
        if self._api_key:
            merged["api_key"] = self._api_key
        return merged or None

    @staticmethod
    def _cache_key(path: str, params: dict[str, Any] | None = None) -> str:
        clean = {key: value for key, value in (params or {}).items() if key != "api_key"}
        if not clean:
            return f"opendota:{path}"
        return f"opendota:{path}?{urlencode(sorted(clean.items()))}"

    async def _cached_get_json(
        self,
        path: str,
        *,
        ttl_seconds: int,
        params: dict[str, Any] | None = None,
        cache_key: str | None = None,
        use_cache: bool = True,
    ) -> Any:
        key = cache_key or self._cache_key(path, params)
        if use_cache:
            cached = await self._cache.get(key)
            if cached is not None:
                try:
                    return json.loads(cached)
                except json.JSONDecodeError:
                    logger.warning("Повреждённое значение в кэше %s — удаляю", key)
                    await self._cache.delete(key)

        data = await self._http.get_json(path, params=self._request_params(params))
        await self._cache.set(
            key,
            json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            ttl_seconds,
        )
        return data

    @staticmethod
    def _validate(model: type[ModelT], data: Any, what: str) -> ModelT:
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise ExternalAPIError("OpenDota", f"Неожиданный формат ответа ({what})") from exc

    @staticmethod
    def _validate_list(model: type[ModelT], data: Any, what: str) -> list[ModelT]:
        if not isinstance(data, list):
            raise ExternalAPIError("OpenDota", f"Ожидался список ({what})")
        try:
            adapter = TypeAdapter(list[model])  # type: ignore[valid-type]
            return adapter.validate_python(data)
        except ValidationError as exc:
            raise ExternalAPIError("OpenDota", f"Неожиданный формат ответа ({what})") from exc

    # ------------------------------------------------------------------
    # Публичные методы
    # ------------------------------------------------------------------

    async def get_heroes(self) -> list[Hero]:
        """Справочник героев (`GET /heroes`), кэш 24 часа."""
        data = await self._cached_get_json(
            "/heroes",
            ttl_seconds=CACHE_TTL_HEROES,
            cache_key=CACHE_KEY_HEROES,
        )
        return self._validate_list(Hero, data, "heroes")

    async def get_player(self, account_id: int, *, use_cache: bool = True) -> PlayerProfile:
        """Профиль игрока (`GET /players/{account_id}`)."""
        data = await self._cached_get_json(
            f"/players/{account_id}",
            ttl_seconds=CACHE_TTL_PROFILE,
            use_cache=use_cache,
        )
        if not isinstance(data, dict):
            raise ExternalAPIError("OpenDota", "Ожидался объект профиля игрока")
        return self._validate(PlayerProfile, data, f"player {account_id}")

    async def get_player_matches(
        self,
        account_id: int,
        limit: int = 10,
        *,
        use_cache: bool = True,
    ) -> list[PlayerMatch]:
        """Последние матчи игрока (`GET /players/{id}/matches?limit=N`)."""
        if limit <= 0:
            return []
        data = await self._cached_get_json(
            f"/players/{account_id}/matches",
            ttl_seconds=CACHE_TTL_PLAYER_MATCHES,
            params={"limit": limit},
            use_cache=use_cache,
        )
        matches = self._validate_list(PlayerMatch, data, f"matches {account_id}")
        return matches[:limit]

    async def get_recent_matches(self, account_id: int) -> list[PlayerMatch]:
        """Последние 20 матчей с расширенной статистикой (`/recentMatches`).

        В отличие от `/players/{id}/matches`, этот эндпоинт отдаёт GPM/XPM,
        урон по героям/строениям, лечение, last hits, lane и party_size.
        """
        data = await self._cached_get_json(
            f"/players/{account_id}/recentMatches",
            ttl_seconds=CACHE_TTL_PLAYER_MATCHES,
        )
        matches = self._validate_list(PlayerMatch, data, f"recent matches {account_id}")
        return matches[:MAX_RECENT_MATCHES]

    async def get_hero_matchups(self, hero_id: int) -> list[HeroMatchup]:
        """Статистика героя против других героев (`GET /heroes/{id}/matchups`)."""
        data = await self._cached_get_json(
            f"/heroes/{hero_id}/matchups",
            ttl_seconds=CACHE_TTL_HERO_MATCHUPS,
        )
        return self._validate_list(HeroMatchup, data, f"matchups {hero_id}")

    async def get_hero_durations(self, hero_id: int) -> list[HeroDuration]:
        """Статистика героя по длительности матчей (`GET /heroes/{id}/durations`)."""
        data = await self._cached_get_json(
            f"/heroes/{hero_id}/durations",
            ttl_seconds=CACHE_TTL_HERO_DURATIONS,
        )
        return self._validate_list(HeroDuration, data, f"durations {hero_id}")

    async def get_item_popularity(self, hero_id: int) -> ItemPopularity:
        """Популярность предметов на герое (`GET /heroes/{id}/itemPopularity`)."""
        data = await self._cached_get_json(
            f"/heroes/{hero_id}/itemPopularity",
            ttl_seconds=CACHE_TTL_ITEM_POPULARITY,
        )
        return self._validate(ItemPopularity, data, f"itemPopularity {hero_id}")

    async def get_match(self, match_id: int) -> MatchDetail:
        """Детальная сводка матча (`GET /matches/{match_id}`)."""
        try:
            data = await self._cached_get_json(
                f"/matches/{match_id}",
                ttl_seconds=CACHE_TTL_MATCH_DETAIL,
            )
        except NotFoundError as exc:
            raise NotFoundError(
                "OpenDota",
                f"Матч {match_id} не найден",
                status=404,
                user_message=f"Матч `{match_id}` не найден в OpenDota.",
            ) from exc
        if not isinstance(data, dict):
            raise ExternalAPIError("OpenDota", "Ожидался объект матча")
        if data.get("error") or not data.get("match_id"):
            raise NotFoundError(
                "OpenDota",
                f"Матч {match_id} не найден",
                status=404,
                user_message=f"Матч `{match_id}` не найден в OpenDota.",
            )
        return self._validate(MatchDetail, data, f"match {match_id}")

    async def search_players(self, query: str, limit: int = 10) -> list[SearchResult]:
        """Поиск игроков по нику (`GET /search?q=...`)."""
        cleaned = query.strip()
        if not cleaned:
            return []
        data = await self._cached_get_json(
            "/search",
            ttl_seconds=CACHE_TTL_SEARCH,
            params={"q": cleaned},
        )
        results = self._validate_list(SearchResult, data, "search")
        return results[:limit]

    async def get_items(self) -> dict[int, ConstantItem]:
        """Справочник предметов (`GET /constants/items`): id -> предмет."""
        data = await self._cached_get_json(
            "/constants/items",
            ttl_seconds=CACHE_TTL_CONSTANTS,
            cache_key=CACHE_KEY_ITEMS,
        )
        if not isinstance(data, dict):
            raise ExternalAPIError("OpenDota", "Ожидался словарь предметов")
        items: dict[int, ConstantItem] = {}
        for item in data.values():
            if not isinstance(item, dict):
                continue
            try:
                parsed = ConstantItem.model_validate(item)
            except ValidationError:
                continue
            if parsed.id > 0 and parsed.dname:
                items[parsed.id] = parsed
        return items
