"""Тесты SteamService: разбор идентификаторов, vanity, новости."""

from __future__ import annotations

import pytest

from models.opendota import PlayerProfile, SearchResult, SteamProfile
from services.steam import SteamService
from utils.errors import ExternalAPIError, NotFoundError, UserError

STEAM_ID64 = "76561198047011640"
ACCOUNT_ID = 86745912


class FakeHttp:
    def __init__(self, responses: dict[str, object] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict]] = []

    async def get_json(self, path: str, *, params=None, headers=None):
        self.calls.append((path, dict(params or {})))
        response = self.responses.get(path, {})
        if isinstance(response, Exception):
            raise response
        return response

    async def close(self) -> None:
        pass


class FakeOpenDota:
    def __init__(
        self,
        *,
        profile: PlayerProfile | None = None,
        profile_error: Exception | None = None,
        search: list[SearchResult] | None = None,
    ) -> None:
        self.profile = profile
        self.profile_error = profile_error
        self.search = search or []
        self.player_calls: list[int] = []
        self.search_calls: list[tuple[str, int]] = []

    async def get_player(self, account_id: int) -> PlayerProfile:
        self.player_calls.append(account_id)
        if self.profile_error is not None:
            raise self.profile_error
        assert self.profile is not None
        return self.profile

    async def search_players(self, query: str, *, limit: int = 20) -> list[SearchResult]:
        self.search_calls.append((query, limit))
        return self.search


def _profile(account_id: int = ACCOUNT_ID) -> PlayerProfile:
    return PlayerProfile(
        profile=SteamProfile(
            account_id=account_id,
            personaname="Arteezy",
            avatarfull="https://example.com/a.jpg",
            profileurl="https://steamcommunity.com/id/arteezy",
            steamid=STEAM_ID64,
        ),
        rank_tier=80,
    )


def _service(http: FakeHttp, opendota: FakeOpenDota, *, api_key: str | None = None) -> SteamService:
    return SteamService(
        opendota=opendota,  # type: ignore[arg-type]
        base_url="https://api.steampowered.com",
        api_key=api_key,
        http=http,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("raw", "account_id", "steam_id64"),
    [
        (STEAM_ID64, ACCOUNT_ID, STEAM_ID64),
        (str(ACCOUNT_ID), ACCOUNT_ID, STEAM_ID64),
        (
            "https://steamcommunity.com/profiles/76561198047011640/",
            ACCOUNT_ID,
            STEAM_ID64,
        ),
        ("steamcommunity.com/profiles/76561198047011640", ACCOUNT_ID, STEAM_ID64),
    ],
)
def test_parse_identifier_numeric(raw: str, account_id: int, steam_id64: str) -> None:
    parsed = SteamService._parse_identifier(raw)  # noqa: SLF001
    assert parsed.account_id == account_id
    assert parsed.steam_id64 == steam_id64
    assert parsed.vanity is None


@pytest.mark.parametrize(
    ("raw", "vanity"),
    [
        ("arteezy", "arteezy"),
        ("amateur_1-x", "amateur_1-x"),
        ("https://steamcommunity.com/id/arteezy/", "arteezy"),
        ("steamcommunity.com/id/arteezy", "arteezy"),
    ],
)
def test_parse_identifier_vanity(raw: str, vanity: str) -> None:
    parsed = SteamService._parse_identifier(raw)  # noqa: SLF001
    assert parsed.vanity == vanity
    assert parsed.account_id is None


@pytest.mark.parametrize(
    "raw",
    [
        "a",
        "имя",
        "https://example.com/id/arteezy",
        "https://steamcommunity.com/groups/test",
        "https://steamcommunity.com/id/bad name",
        "https://steamcommunity.com.evil.example/id/arteezy",
    ],
)
def test_parse_identifier_invalid(raw: str) -> None:
    with pytest.raises(UserError):
        SteamService._parse_identifier(raw)  # noqa: SLF001


async def test_resolve_identifier_numeric() -> None:
    http = FakeHttp()
    opendota = FakeOpenDota(profile=_profile())
    service = _service(http, opendota)
    resolved = await service.resolve_identifier(STEAM_ID64)
    assert resolved.account_id == ACCOUNT_ID
    assert resolved.steam_id64 == STEAM_ID64
    assert resolved.persona_name == "Arteezy"
    assert resolved.rank_tier == 80
    assert resolved.avatar_url == "https://example.com/a.jpg"
    assert opendota.player_calls == [ACCOUNT_ID]
    assert http.calls == []


async def test_resolve_identifier_profile_not_found_without_steam_key() -> None:
    opendota = FakeOpenDota(profile_error=NotFoundError("OpenDota", "not found", status=404))
    service = _service(FakeHttp(), opendota)
    with pytest.raises(UserError) as exc_info:
        await service.resolve_identifier(str(ACCOUNT_ID))
    assert "не найден" in str(exc_info.value)


async def test_resolve_identifier_profile_not_found_falls_back_to_steam_summary() -> None:
    http = FakeHttp(
        {
            "/ISteamUser/GetPlayerSummaries/v2/": {
                "response": {
                    "players": [
                        {
                            "steamid": STEAM_ID64,
                            "personaname": "VinnyBLive",
                            "profileurl": "https://steamcommunity.com/id/Friends/",
                            "avatarfull": "https://example.com/avatar.jpg",
                            "communityvisibilitystate": 1,
                        }
                    ]
                }
            }
        }
    )
    opendota = FakeOpenDota(profile_error=NotFoundError("OpenDota", "not found", status=404))
    service = _service(http, opendota, api_key="steam-secret")
    resolved = await service.resolve_identifier(STEAM_ID64)
    assert resolved.account_id == ACCOUNT_ID
    assert resolved.steam_id64 == STEAM_ID64
    assert resolved.persona_name == "VinnyBLive"
    assert resolved.rank_tier is None
    assert resolved.profile_url == "https://steamcommunity.com/id/Friends/"
    assert resolved.avatar_url == "https://example.com/avatar.jpg"
    path, params = http.calls[0]
    assert path == "/ISteamUser/GetPlayerSummaries/v2/"
    assert params == {"key": "steam-secret", "steamids": STEAM_ID64, "format": "json"}


async def test_resolve_identifier_hidden_profile_falls_back_to_steam_summary() -> None:
    http = FakeHttp(
        {
            "/ISteamUser/GetPlayerSummaries/v2/": {
                "response": {"players": [{"steamid": STEAM_ID64, "personaname": "Hidden"}]}
            }
        }
    )
    opendota = FakeOpenDota(profile=PlayerProfile(profile=None))
    service = _service(http, opendota, api_key="steam-secret")
    resolved = await service.resolve_identifier(str(ACCOUNT_ID))
    assert resolved.persona_name == "Hidden"
    assert resolved.account_id == ACCOUNT_ID


async def test_resolve_identifier_steam_summary_empty_raises() -> None:
    http = FakeHttp({"/ISteamUser/GetPlayerSummaries/v2/": {"response": {"players": []}}})
    opendota = FakeOpenDota(profile_error=NotFoundError("OpenDota", "not found", status=404))
    service = _service(http, opendota, api_key="steam-secret")
    with pytest.raises(UserError) as exc_info:
        await service.resolve_identifier(str(ACCOUNT_ID))
    assert "не найден" in str(exc_info.value)


async def test_resolve_vanity_private_profile_via_steam_api() -> None:
    http = FakeHttp(
        {
            "/ISteamUser/ResolveVanityURL/v1/": {"response": {"success": 1, "steamid": STEAM_ID64}},
            "/ISteamUser/GetPlayerSummaries/v2/": {
                "response": {"players": [{"steamid": STEAM_ID64, "personaname": "VinnyBLive"}]}
            },
        }
    )
    opendota = FakeOpenDota(profile_error=NotFoundError("OpenDota", "not found", status=404))
    service = _service(http, opendota, api_key="steam-secret")
    resolved = await service.resolve_identifier("Friends")
    assert resolved.account_id == ACCOUNT_ID
    assert resolved.persona_name == "VinnyBLive"


async def test_resolve_identifier_hidden_profile() -> None:
    opendota = FakeOpenDota(profile=PlayerProfile(profile=None))
    service = _service(FakeHttp(), opendota)
    with pytest.raises(UserError) as exc_info:
        await service.resolve_identifier(str(ACCOUNT_ID))
    assert "профиль" in str(exc_info.value).lower()


async def test_resolve_identifier_empty() -> None:
    service = _service(FakeHttp(), FakeOpenDota())
    with pytest.raises(UserError):
        await service.resolve_identifier("   ")


async def test_resolve_vanity_via_steam_api() -> None:
    http = FakeHttp(
        {
            "/ISteamUser/ResolveVanityURL/v1/": {
                "response": {"success": 1, "steamid": STEAM_ID64}
            }
        }
    )
    opendota = FakeOpenDota(profile=_profile())
    service = _service(http, opendota, api_key="steam-secret")
    resolved = await service.resolve_identifier("https://steamcommunity.com/id/arteezy")
    assert resolved.account_id == ACCOUNT_ID
    path, params = http.calls[0]
    assert path == "/ISteamUser/ResolveVanityURL/v1/"
    assert params == {"key": "steam-secret", "vanityurl": "arteezy", "format": "json"}
    assert opendota.search_calls == []


async def test_resolve_vanity_falls_back_to_opendota_search() -> None:
    http = FakeHttp(
        {"/ISteamUser/ResolveVanityURL/v1/": {"response": {"success": 42}}}
    )
    opendota = FakeOpenDota(
        profile=_profile(),
        search=[
            SearchResult(account_id=111, personaname="someone"),
            SearchResult(account_id=ACCOUNT_ID, personaname="Arteezy"),
        ],
    )
    service = _service(http, opendota, api_key="steam-secret")
    resolved = await service.resolve_identifier("arteezy")
    assert resolved.account_id == ACCOUNT_ID
    assert opendota.search_calls == [("arteezy", 20)]


async def test_resolve_vanity_without_steam_key_uses_search_casefold() -> None:
    http = FakeHttp()
    opendota = FakeOpenDota(
        profile=_profile(),
        search=[SearchResult(account_id=ACCOUNT_ID, personaname="ARTEEZY")],
    )
    service = _service(http, opendota)
    resolved = await service.resolve_identifier("arteezy")
    assert resolved.account_id == ACCOUNT_ID
    # Без ключа Steam API не вызывается.
    assert http.calls == []


async def test_resolve_vanity_without_steam_key_single_result_fallback() -> None:
    opendota = FakeOpenDota(
        profile=_profile(111),
        search=[SearchResult(account_id=111, personaname="DifferentName")],
    )
    service = _service(FakeHttp(), opendota)
    resolved = await service.resolve_identifier("arteezy")
    assert resolved.account_id == 111


async def test_resolve_vanity_ambiguous_or_missing() -> None:
    opendota = FakeOpenDota(
        profile=_profile(),
        search=[
            SearchResult(account_id=1, personaname="Artemis"),
            SearchResult(account_id=2, personaname="Art2"),
        ],
    )
    service = _service(FakeHttp(), opendota)
    with pytest.raises(UserError) as exc_info:
        await service.resolve_identifier("art")
    assert "несколько игроков" in str(exc_info.value)

    opendota.search = []
    with pytest.raises(UserError) as exc_info:
        await service.resolve_identifier("nobody")
    assert "не найден" in str(exc_info.value)


async def test_resolve_vanity_steam_api_error_falls_back() -> None:
    http = FakeHttp(
        {
            "/ISteamUser/ResolveVanityURL/v1/": ExternalAPIError(
                "Steam", "boom", status=500
            )
        }
    )
    opendota = FakeOpenDota(
        profile=_profile(),
        search=[SearchResult(account_id=ACCOUNT_ID, personaname="arteezy")],
    )
    service = _service(http, opendota, api_key="k")
    resolved = await service.resolve_identifier("arteezy")
    assert resolved.account_id == ACCOUNT_ID


def _news_payload() -> dict:
    return {
        "appnews": {
            "appid": 570,
            "count": 4,
            "newsitems": [
                {
                    "gid": "1",
                    "title": "7.42a Gameplay Patch",
                    "url": "https://example.com/1",
                    "contents": "notes",
                    "date": 100,
                    "feedname": "steam_community_announcements",
                    "tags": ["patchnotes"],
                },
                {
                    "gid": "2",
                    "title": "Dota 2 Update - 12/7/2026",
                    "url": "https://example.com/2",
                    "contents": "hotfix",
                    "date": 200,
                    "feedname": "steam_community_announcements",
                    "tags": None,
                },
                {
                    "gid": "3",
                    "title": "NEW HERO: Ringmaster",
                    "url": "https://example.com/3",
                    "contents": "hero",
                    "date": 300,
                    "feedname": "steam_community_announcements",
                    "tags": [],
                },
                {
                    "gid": "4",
                    "title": "7.43 Gameplay Patch",
                    "url": "https://example.com/4",
                    "contents": "external",
                    "date": 400,
                    "feedname": "external_feed",
                    "tags": ["patchnotes"],
                },
            ],
        }
    }


async def test_get_news_and_latest_patch_news() -> None:
    http = FakeHttp({"/ISteamNews/GetNewsForApp/v2/": _news_payload()})
    service = _service(http, FakeOpenDota())
    items = await service.get_news()
    assert len(items) == 4
    assert items[1].tags == []
    latest = await service.get_latest_patch_news()
    assert latest.gid == "2"  # самая свежая официальная патч-новость
    path, params = http.calls[0]
    assert path == "/ISteamNews/GetNewsForApp/v2/"
    assert params["appid"] == 570 and params["format"] == "json"


async def test_get_latest_patch_news_none_raises() -> None:
    payload = _news_payload()
    payload["appnews"]["newsitems"] = [payload["appnews"]["newsitems"][2]]  # NEW HERO
    http = FakeHttp({"/ISteamNews/GetNewsForApp/v2/": payload})
    service = _service(http, FakeOpenDota())
    with pytest.raises(ExternalAPIError):
        await service.get_latest_patch_news()


async def test_get_news_bad_format_raises() -> None:
    http = FakeHttp({"/ISteamNews/GetNewsForApp/v2/": {"unexpected": True}})
    service = _service(http, FakeOpenDota())
    with pytest.raises(ExternalAPIError):
        await service.get_news()


async def test_steam_service_close_only_owned_http() -> None:
    service = _service(FakeHttp(), FakeOpenDota())
    await service.close()  # внешний http не закрывается и не падает
