"""Steam: разрешение SteamID/vanity, профиль через OpenDota и новости Dota 2."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from pydantic import ValidationError

from config import (
    DOTA2_APP_ID,
    MAX_RETRY_WAIT_SECONDS,
    PATCH_NEWS_COUNT,
    PATCH_NEWS_FEEDNAME,
    PATCH_NEWS_LOCALE,
    PATCH_NEWS_TAG,
    STEAM_ID64_BASE,
)
from models.patches import SteamNewsItem, SteamNewsResponse
from services.http import HttpClient
from services.opendota import OpenDotaService
from services.rate_limiter import RateLimiter
from utils.errors import ExternalAPIError, NotFoundError, UserError

logger = logging.getLogger(__name__)

_STEAM_NEWS_PATH = "/ISteamNews/GetNewsForApp/v2/"
_STEAM_RESOLVE_VANITY_PATH = "/ISteamUser/ResolveVanityURL/v1/"
_STEAM_PLAYER_SUMMARIES_PATH = "/ISteamUser/GetPlayerSummaries/v2/"
_VANITY_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
_PATCH_TITLE_RE = re.compile(r"\b(?:patch|gameplay|balance|update)\b", re.IGNORECASE)
_PATCH_VERSION_RE = re.compile(r"(?<![\d.])(\d+\.\d+[a-z]?)(?![\d.])", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ResolvedSteam:
    """Проверенный профиль Steam, пригодный для сохранения в БД."""

    account_id: int
    steam_id64: str
    persona_name: str
    profile_url: str | None = None
    avatar_url: str | None = None
    rank_tier: int | None = None


def extract_patch_version(title: str) -> str | None:
    """Извлекает версию патча из заголовка новости (`7.42a Gameplay Patch`)."""
    match = _PATCH_VERSION_RE.search(title or "")
    return match.group(1).lower() if match else None


def is_patch_news(item: SteamNewsItem) -> bool:
    """Является ли официальная новость Steam новостью о патче.

    Учитываются только посты из официального community-фида Dota 2. Патчем
    считается новость с тегом `patchnotes` или заголовком, содержащим
    patch/gameplay/balance/update (например, «Dota 2 Update - 12/7/2026»,
    «7.42 Gameplay Update», «Gameplay Patch 7.41e and Summer Scrub»).
    """
    if item.feedname != PATCH_NEWS_FEEDNAME:
        return False
    tags = {tag.lower() for tag in item.tags}
    if PATCH_NEWS_TAG in tags:
        return True
    return bool(_PATCH_TITLE_RE.search(item.title))


def _account_id_from_numeric(value: str) -> tuple[int, str]:
    """Преобразует SteamID64 или account_id (SteamID32) в account_id и SteamID64."""
    if not value.isdigit():
        raise UserError("Steam ID должен состоять из цифр.")
    number = int(value)
    if len(value) == 17 and value.startswith("7656119"):
        account_id = number - STEAM_ID64_BASE
        if not 0 < account_id < 2**32:
            raise UserError("Некорректный SteamID64: проверьте 17 цифр идентификатора.")
        return account_id, str(number)
    if len(value) <= 10:
        account_id = number
        if not 0 < account_id < 2**32:
            raise UserError("Некорректный account_id Steam.")
        return account_id, str(account_id + STEAM_ID64_BASE)
    raise UserError(
        "Не удалось распознать Steam ID. Укажите SteamID64 (17 цифр), "
        "account_id (до 10 цифр) или vanity-имя из steamcommunity.com/id/...."
    )


def parse_steam_numeric_id(value: str) -> tuple[int, str]:
    """Публичная обёртка: SteamID64/account_id → `(account_id, steam_id64)`."""
    return _account_id_from_numeric((value or "").strip())


@dataclass(frozen=True, slots=True)
class _ParsedReference:
    """Результат разбора идентификатора: либо account_id, либо vanity."""

    account_id: int | None = None
    steam_id64: str | None = None
    vanity: str | None = None


class SteamService:
    """Регистрация по Steam ID / vanity и получение новостей Dota 2."""

    def __init__(
        self,
        *,
        opendota: OpenDotaService,
        base_url: str,
        api_key: str | None = None,
        http: HttpClient | None = None,
        requests_per_minute: int = 120,
        requests_per_day: int = 100000,
        timeout_seconds: float = 15.0,
        max_attempts: int = 4,
        backoff_base: float = 1.0,
        backoff_max: float = 8.0,
    ) -> None:
        self._opendota = opendota
        self._api_key = api_key
        self._owns_http = http is None
        if http is None:
            limiter = RateLimiter(
                "Steam",
                requests_per_minute=requests_per_minute,
                requests_per_day=requests_per_day,
                max_wait_seconds=MAX_RETRY_WAIT_SECONDS,
            )
            http = HttpClient(
                base_url=base_url.rstrip("/"),
                service_name="Steam",
                limiter=limiter,
                timeout=timeout_seconds,
                max_attempts=max_attempts,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
            )
        self._http = http

    async def close(self) -> None:
        if self._owns_http:
            await self._http.close()

    # ------------------------------------------------------------------
    # Новости
    # ------------------------------------------------------------------

    async def get_news(self, count: int = PATCH_NEWS_COUNT) -> list[SteamNewsItem]:
        """Возвращает последние новости Dota 2 из Steam News API."""
        data = await self._http.get_json(
            _STEAM_NEWS_PATH,
            params={
                "appid": DOTA2_APP_ID,
                "count": count,
                "maxlength": 0,
                "format": "json",
                "l": PATCH_NEWS_LOCALE,
            },
        )
        try:
            parsed = SteamNewsResponse.model_validate(data)
        except ValidationError as exc:
            raise ExternalAPIError("Steam", "Неожиданный формат ответа новостей") from exc
        return parsed.appnews.newsitems

    async def get_latest_patch_news(self, count: int = PATCH_NEWS_COUNT) -> SteamNewsItem:
        """Находит самую свежую официальную новость о патче."""
        news = await self.get_news(count=count)
        patch_news = [item for item in news if is_patch_news(item)]
        if not patch_news:
            raise ExternalAPIError(
                "Steam", "В последних новостях Dota 2 не найдено ни одного патча"
            )
        patch_news.sort(
            key=lambda item: (item.date, int(item.gid) if item.gid.isdigit() else 0),
            reverse=True,
        )
        return patch_news[0]

    # ------------------------------------------------------------------
    # Регистрация
    # ------------------------------------------------------------------

    async def resolve_identifier(self, identifier: str) -> ResolvedSteam:
        """Разрешает SteamID64 / account_id / vanity и проверяет профиль в OpenDota."""
        cleaned = (identifier or "").strip()
        if not cleaned:
            raise UserError("Укажите SteamID64, account_id или vanity-имя.")

        reference = self._parse_identifier(cleaned)
        if reference.vanity is not None:
            account_id, steam_id64 = await self._resolve_vanity(reference.vanity)
        else:
            assert reference.account_id is not None and reference.steam_id64 is not None
            account_id, steam_id64 = reference.account_id, reference.steam_id64
        return await self._fetch_profile(account_id, steam_id64)

    @staticmethod
    def _parse_identifier(value: str) -> _ParsedReference:
        """Разбирает числовой ID, ссылку Steam или vanity-имя."""
        if value.isdigit():
            account_id, steam_id64 = _account_id_from_numeric(value)
            return _ParsedReference(account_id=account_id, steam_id64=steam_id64)

        if "steamcommunity.com/" in value or value.startswith(("http://", "https://")):
            full_url = value if value.startswith(("http://", "https://")) else f"https://{value}"
            parsed = urlsplit(full_url)
            host = (parsed.hostname or "").lower()
            if host not in {"steamcommunity.com", "www.steamcommunity.com"}:
                raise UserError(
                    "Ссылка должна вести на steamcommunity.com: "
                    "`steamcommunity.com/id/<vanity>` или `steamcommunity.com/profiles/<SteamID64>`."
                )
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) < 2 or parts[0] not in {"id", "profiles"}:
                raise UserError(
                    "Поддерживаются ссылки вида `steamcommunity.com/id/<vanity>` "
                    "и `steamcommunity.com/profiles/<SteamID64>`."
                )
            tail = unquote(parts[1])
            if parts[0] == "profiles":
                account_id, steam_id64 = _account_id_from_numeric(tail)
                return _ParsedReference(account_id=account_id, steam_id64=steam_id64)
            if not _VANITY_RE.match(tail):
                raise UserError("Некорректное vanity-имя в ссылке Steam.")
            return _ParsedReference(vanity=tail)

        if not _VANITY_RE.match(value):
            raise UserError(
                "Некорректный Steam ID или vanity-имя. Примеры: `76561198047011640`, "
                "`86745912`, `arteezy` или `https://steamcommunity.com/id/arteezy`."
            )
        return _ParsedReference(vanity=value)

    async def _resolve_vanity(self, vanity: str) -> tuple[int, str]:
        steamid64 = await self._resolve_vanity_via_steam_api(vanity)
        if steamid64:
            return _account_id_from_numeric(steamid64)
        return await self._resolve_vanity_via_opendota(vanity)

    async def _resolve_vanity_via_steam_api(self, vanity: str) -> str | None:
        """ResolveVanityURL (требует STEAM_API_KEY); None при отсутствии/неудаче."""
        if not self._api_key:
            return None
        try:
            data = await self._http.get_json(
                _STEAM_RESOLVE_VANITY_PATH,
                params={"key": self._api_key, "vanityurl": vanity, "format": "json"},
            )
        except ExternalAPIError as exc:
            logger.warning("ResolveVanityURL недоступен для %s: %s", vanity, exc)
            return None
        response = data.get("response") if isinstance(data, dict) else None
        if isinstance(response, dict) and response.get("success") == 1:
            steamid = response.get("steamid")
            if steamid and str(steamid).isdigit():
                return str(steamid)
        logger.info("ResolveVanityURL не нашёл vanity %r — пробую поиск OpenDota", vanity)
        return None

    async def _resolve_vanity_via_opendota(self, vanity: str) -> tuple[int, str]:
        """Фолбэк без STEAM_API_KEY: точное совпадение ника в OpenDota /search."""
        results = await self._opendota.search_players(vanity, limit=20)
        if not results:
            raise UserError(
                f"Игрок с vanity-именем `{vanity}` не найден. Укажите SteamID64/account_id "
                "или добавьте STEAM_API_KEY для точного разрешения vanity-ссылок."
            )
        exact_case = [item for item in results if item.personaname == vanity]
        if len(exact_case) == 1:
            return _account_id_from_numeric(str(exact_case[0].account_id))
        exact_casefold = [
            item for item in results if item.personaname.casefold() == vanity.casefold()
        ]
        if len(exact_casefold) == 1:
            return _account_id_from_numeric(str(exact_casefold[0].account_id))
        if len(results) == 1:
            return _account_id_from_numeric(str(results[0].account_id))
        candidates = ", ".join(
            f"{item.personaname} (`{item.account_id}`)" for item in results[:5]
        )
        raise UserError(
            f"По vanity `{vanity}` найдено несколько игроков: {candidates}. "
            "Укажите account_id или SteamID64 явно (или добавьте STEAM_API_KEY)."
        )

    async def _fetch_steam_summary(self, steam_id64: str) -> ResolvedSteam | None:
        """Профиль из Steam Web API (GetPlayerSummaries), если OpenDota не знает игрока.

        Закрытый профиль Steam (`communityvisibilitystate != 3`) часто отсутствует
        в OpenDota (404), но Steam API всё равно возвращает ник, аватар и ссылку.
        """
        if not self._api_key:
            return None
        try:
            data = await self._http.get_json(
                _STEAM_PLAYER_SUMMARIES_PATH,
                params={"key": self._api_key, "steamids": steam_id64, "format": "json"},
            )
        except ExternalAPIError as exc:
            logger.warning("GetPlayerSummaries недоступен для %s: %s", steam_id64, exc)
            return None
        response = data.get("response") if isinstance(data, dict) else None
        players = response.get("players") if isinstance(response, dict) else None
        if not isinstance(players, list) or not players:
            return None
        player = players[0]
        if not isinstance(player, dict):
            return None
        steamid = str(player.get("steamid") or steam_id64)
        try:
            account_id, parsed_steam_id64 = _account_id_from_numeric(steamid)
        except UserError:
            return None
        persona = player.get("personaname")
        return ResolvedSteam(
            account_id=account_id,
            steam_id64=parsed_steam_id64,
            persona_name=str(persona) if persona else f"Player {account_id}",
            profile_url=player.get("profileurl") or None,
            avatar_url=player.get("avatarfull") or None,
            rank_tier=None,
        )

    async def _fetch_profile(self, account_id: int, fallback_steam_id64: str) -> ResolvedSteam:
        try:
            profile = await self._opendota.get_player(account_id)
        except NotFoundError as exc:
            steam_summary = await self._fetch_steam_summary(fallback_steam_id64)
            if steam_summary is not None:
                logger.info(
                    "Аккаунт %s отсутствует в OpenDota — регистрирую по данным Steam API",
                    account_id,
                )
                return steam_summary
            raise UserError(
                f"Игрок со Steam account_id `{account_id}` не найден в OpenDota. "
                "Возможно, профиль Dota 2 скрыт или ещё не проиндексирован: "
                "откройте его в клиенте и повторите попытку. "
                "Также проверьте SteamID64/account_id."
            ) from exc
        if profile.profile is None:
            steam_summary = await self._fetch_steam_summary(fallback_steam_id64)
            if steam_summary is not None:
                return steam_summary
            raise UserError(
                f"OpenDota не отдал профиль для account_id `{account_id}`. "
                "Возможно, профиль скрыт или ещё не индексирован."
            )
        steam_profile = profile.profile
        return ResolvedSteam(
            account_id=account_id,
            steam_id64=steam_profile.steamid or fallback_steam_id64,
            persona_name=steam_profile.personaname or f"Player {account_id}",
            profile_url=steam_profile.profileurl,
            avatar_url=steam_profile.avatarfull,
            rank_tier=profile.rank_tier,
        )
