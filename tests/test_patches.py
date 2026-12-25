"""Тесты парсинга патчей, Steam-хэлперов и PatchService (без сети)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from config import PATCH_SOURCE_STEAM_NEWS
from models.patches import PatchState, SteamNewsItem
from services.patches import (
    PatchService,
    format_hero_change_lines,
    parse_general_notes,
    parse_hero_changes,
)
from services.steam import (
    extract_patch_version,
    is_patch_news,
    parse_steam_numeric_id,
)
from utils.errors import ExternalAPIError, UserError

UTC = timezone.utc
T0 = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def _news(
    gid: str = "100",
    title: str = "7.42a Gameplay Patch",
    date: int = 1_772_000_000,
    contents: str = "Patch notes text",
    feedname: str = "steam_community_announcements",
    tags: list[str] | None = None,
    url: str = "https://store.steampowered.com/news/app/570/view/100",
) -> SteamNewsItem:
    return SteamNewsItem(
        gid=gid,
        title=title,
        url=url,
        contents=contents,
        date=date,
        feedname=feedname,
        tags=tags or [],
    )


# ---------------------------------------------------------------------------
# Steam-хэлперы
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("7.42a Gameplay Patch", "7.42a"),
        ("DOTA 2 PATCH 7.41E", "7.41e"),
        ("Gameplay patch 7.40 is out", "7.40"),
        ("Dota 2 Update - 12/7/2026", None),
        ("NEW HERO: Ringmaster", None),
        ("", None),
        ("version 7.42.1", None),
    ],
)
def test_extract_patch_version(title: str, expected: str | None) -> None:
    assert extract_patch_version(title) == expected


def test_is_patch_news_rules() -> None:
    assert is_patch_news(_news(title="7.42a Gameplay Patch")) is True
    assert is_patch_news(_news(title="Dota 2 Update - 12/7/2026")) is True
    assert is_patch_news(_news(title="Something", tags=["PatchNotes"])) is True
    assert is_patch_news(_news(title="NEW HERO", tags=[])) is False
    # Чужой фид (например, внешняя новость/блог) — не патч, даже с тегом.
    assert is_patch_news(_news(title="7.42a Gameplay Patch", feedname="other")) is False
    assert is_patch_news(_news(title="NEW HERO: Ringmaster", tags=["patchnotes"])) is True


@pytest.mark.parametrize(
    ("raw", "account_id", "steam_id64"),
    [
        ("76561198047011640", 86745912, "76561198047011640"),
        ("86745912", 86745912, "76561198047011640"),
        ("1", 1, "76561197960265729"),
    ],
)
def test_parse_steam_numeric_id(raw: str, account_id: int, steam_id64: str) -> None:
    assert parse_steam_numeric_id(raw) == (account_id, steam_id64)


@pytest.mark.parametrize("raw", ["", "abc", "12345678901234567", "0", "76561197000000000"])
def test_parse_steam_numeric_id_invalid(raw: str) -> None:
    with pytest.raises(UserError):
        parse_steam_numeric_id(raw)


# ---------------------------------------------------------------------------
# Парсинг datafeed
# ---------------------------------------------------------------------------


DATAFEED = {
    "patch_number": "7.42a",
    "heroes": [
        {
            "hero_id": 2,
            "hero_notes": ["<b>Base damage</b> decreased by 2<br>Base armor increased by 1"],
            "talent_notes": [{"note": "Level 10 talent: +8 Strength", "indent_level": 1}],
            "abilities": [
                {
                    "ability_id": 5001,
                    "ability_notes": [
                        {"note": "Damage: 100 -> 90", "indent_level": 1},
                        {"note": "Cooldown: 14 -> 12", "indent_level": 1},
                    ],
                },
                {"ability_id": 5001, "ability_notes": [{"note": "Now pierces immunity"}]},
                {"ability_id": 5002, "ability_notes": []},
            ],
            "subsections": [
                {
                    "title": "Innate",
                    "general_notes": ["New innate text"],
                    "abilities": [{"ability_id": 0, "notes": ["Some effect"]}],
                },
                {"title": "Empty", "general_notes": [], "abilities": []},
            ],
        },
        {
            "hero_id": 999,
            "hero_notes": ["Other hero"],
        },
        {"hero_id": "bad"},
    ],
}


def test_parse_hero_changes_full() -> None:
    changes = parse_hero_changes(DATAFEED, 2)
    assert changes.hero_id == 2
    assert changes.is_empty is False
    assert changes.hero_notes == [
        "Base damage decreased by 2\nBase armor increased by 1"
    ]
    assert changes.talent_notes == ["Level 10 talent: +8 Strength"]
    # Дубли ability_id объединены.
    assert len(changes.abilities) == 1
    assert changes.abilities[0].ability_id == 5001
    assert changes.abilities[0].notes == [
        "Damage: 100 -> 90",
        "Cooldown: 14 -> 12",
        "Now pierces immunity",
    ]
    assert len(changes.subsections) == 1
    sub = changes.subsections[0]
    assert sub.title == "Innate"
    assert sub.general_notes == ["New innate text"]
    assert sub.abilities[0].ability_id == 0
    assert sub.abilities[0].notes == ["Some effect"]


def test_parse_hero_changes_missing_or_invalid() -> None:
    assert parse_hero_changes(DATAFEED, 1).is_empty is True
    assert parse_hero_changes({}, 2).is_empty is True
    assert parse_hero_changes({"heroes": "bad"}, 2).is_empty is True
    assert parse_hero_changes(None, 2).is_empty is True


def test_format_hero_change_lines() -> None:
    changes = parse_hero_changes(DATAFEED, 2)
    lines = format_hero_change_lines(changes)
    text = "\n".join(lines)
    assert "**Общие изменения**" in text
    assert "• Base damage decreased by 2" in text
    assert "\n  Base armor increased by 1" in text
    assert "**Таланты**" in text
    assert "**Способности**" in text
    assert "**Способность #5001**" in text
    assert "**Способность**" in text
    assert "**Innate**" in text
    assert "• Some effect" in text
    # Нет пустых хвостовых строк и лишних разделов.
    assert lines[-1] != ""


def test_parse_general_notes() -> None:
    sections = parse_general_notes(
        {
            "general_notes": [
                {"title": "Items", "generic": [{"note": "Blink Dagger <i>cost</i> changed"}]},
                {"title": "Map", "notes": ["Roshan moved"]},
                {"title": "Empty", "generic": []},
            ]
        }
    )
    assert sections == [
        ("Items", ["Blink Dagger cost changed"]),
        ("Map", ["Roshan moved"]),
    ]
    assert parse_general_notes([]) == []
    assert parse_general_notes({"general_notes": "bad"}) == []


# ---------------------------------------------------------------------------
# PatchService
# ---------------------------------------------------------------------------


class FakeSteam:
    def __init__(self, news: list[SteamNewsItem]) -> None:
        self.news = news
        self.news_calls = 0

    async def get_news(self, count: int = 30) -> list[SteamNewsItem]:
        self.news_calls += 1
        return list(self.news)

    async def get_latest_patch_news(self, count: int = 30) -> SteamNewsItem:
        patches = [item for item in self.news if is_patch_news(item)]
        if not patches:
            raise ExternalAPIError("Steam", "нет патчей")
        patches.sort(
            key=lambda item: (item.date, int(item.gid) if item.gid.isdigit() else 0),
            reverse=True,
        )
        return patches[0]


class FakeDatafeedHttp:
    def __init__(self, responses: dict[str, dict | Exception] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict]] = []
        self.closed = False

    async def get_json(self, path: str, *, params=None, headers=None):
        self.calls.append((path, dict(params or {})))
        version = (params or {}).get("version")
        response = self.responses.get(version, {"success": True, "patch_number": version})
        if isinstance(response, Exception):
            raise response
        return response

    async def close(self) -> None:
        self.closed = True


class FakeLLM:
    def __init__(self, result: str | None = None, enabled: bool = True) -> None:
        self.result = result
        self.enabled = enabled
        self.calls: list[dict] = []

    async def summarize_patch(self, *, title: str, version: str | None, text: str):
        self.calls.append({"title": title, "version": version, "text": text})
        return self.result


def _service(repos, *, news, datafeed=None, llm=None, notify=False):
    steam = FakeSteam(news)
    datafeed_http = FakeDatafeedHttp(datafeed)
    service = PatchService(
        steam=steam,  # type: ignore[arg-type]
        repository=repos.patches,
        llm=llm,  # type: ignore[arg-type]
        notify_on_first_run=notify,
        datafeed_http=datafeed_http,  # type: ignore[arg-type]
    )
    return service, steam, datafeed_http


async def test_patch_first_run_seeds_without_notification(repos) -> None:
    news = [_news(gid="1", title="7.42a Gameplay Patch", contents="<b>7.42a</b> notes")]
    llm = FakeLLM(result=None)
    service, _, datafeed_http = _service(repos, news=news, llm=llm)

    assert await service.check_and_prepare() is None
    stored = await repos.patches.get_state(PATCH_SOURCE_STEAM_NEWS)
    assert stored is not None
    assert stored.external_id == "1"
    assert stored.version == "7.42a"
    assert stored.summary is not None and "7.42a" in stored.summary
    assert stored.raw_content == "7.42a notes"
    assert stored.content_hash == PatchService.compute_hash(news[0])
    assert stored.datafeed_json is not None
    assert json.loads(stored.datafeed_json)["patch_number"] == "7.42a"
    # LLM вызван (он включён и вернул None → fallback на сырой текст).
    assert len(llm.calls) == 1
    assert datafeed_http.calls[0][1] == {"version": "7.42a", "language": "english"}

    # Повторная проверка: хэш совпал — ничего не делаем, LLM не вызывается.
    assert await service.check_and_prepare() is None
    assert len(llm.calls) == 1


async def test_patch_notify_on_first_run_returns_update(repos) -> None:
    news = [_news(gid="1", title="Dota 2 Update - 12/7/2026", contents="Hotfix text")]
    service, _, datafeed_http = _service(repos, news=news, notify=True)
    update = await service.check_and_prepare()
    assert update is not None
    assert update.state.version is None
    assert update.state.datafeed_json is None
    # datafeed не запрашивается для новости без версии.
    assert datafeed_http.calls == []
    assert await repos.patches.get_state(PATCH_SOURCE_STEAM_NEWS) is None

    await service.commit_state(update.state)
    stored = await repos.patches.get_state(PATCH_SOURCE_STEAM_NEWS)
    assert stored is not None and stored.title == "Dota 2 Update - 12/7/2026"
    assert stored.url.startswith("https://store.steampowered.com/news/app/570/view/")


async def test_patch_detects_new_version_and_uses_llm_summary(repos) -> None:
    first = _news(gid="1", title="7.42 Gameplay Patch", contents="old patch")
    service, steam, _ = _service(repos, news=[first])
    assert await service.check_and_prepare() is None  # seed

    second = _news(gid="2", title="7.42a Gameplay Patch", contents="new patch", date=1_772_000_500)
    steam.news = [second]
    llm = FakeLLM(result="Краткая сводка от LLM")
    service._llm = llm  # noqa: SLF001
    update = await service.check_and_prepare()
    assert update is not None
    assert update.state.version == "7.42a"
    assert update.state.summary == "Краткая сводка от LLM"
    assert update.state.external_id == "2"
    # До commit_state() в БД всё ещё seed-состояние первой новости.
    before_commit = await repos.patches.get_state(PATCH_SOURCE_STEAM_NEWS)
    assert before_commit is not None
    assert before_commit.external_id == first.gid
    assert before_commit.content_hash == PatchService.compute_hash(first)
    await service.commit_state(update.state)
    stored = await repos.patches.get_state(PATCH_SOURCE_STEAM_NEWS)
    assert stored is not None and stored.external_id == "2"
    assert stored.summary == "Краткая сводка от LLM"


async def test_patch_llm_failure_falls_back_to_raw_text(repos) -> None:
    class BrokenLLM:
        enabled = True

        async def summarize_patch(self, **kwargs):
            return None

    news = [_news(gid="5", title="7.42a Gameplay Patch", contents="<p>Line one</p><p>Line two</p>")]
    service, _, _ = _service(repos, news=news, llm=BrokenLLM(), notify=True)
    update = await service.check_and_prepare()
    assert update is not None
    assert update.state.summary == "Line one\nLine two"
    assert update.state.raw_content == "Line one\nLine two"


async def test_patch_datafeed_failure_is_tolerated(repos) -> None:
    news = [_news(gid="6", title="7.42a Gameplay Patch")]
    datafeed = {"7.42a": ExternalAPIError("DotaPatch", "boom", status=500)}
    service, _, _ = _service(repos, news=news, datafeed=datafeed, notify=True)
    update = await service.check_and_prepare()
    assert update is not None
    assert update.state.datafeed_json is None
    assert update.state.version == "7.42a"


async def test_patch_get_latest_state_returns_fresh_unsaved(repos) -> None:
    first = _news(gid="1", title="7.42 Gameplay Patch", contents="old", date=1_772_000_000)
    service, steam, _ = _service(repos, news=[first])
    assert await service.check_and_prepare() is None  # seed
    second = _news(gid="2", title="7.42a Gameplay Patch", contents="new", date=1_772_000_500)
    steam.news = [second]
    state = await service.get_latest_state()
    assert state is not None and state.external_id == "2"
    # Состояние в БД не перезаписано (это сделает фоновый цикл после отправки).
    stored = await repos.patches.get_state(PATCH_SOURCE_STEAM_NEWS)
    assert stored is not None and stored.external_id == "1"


async def test_patch_get_latest_state_falls_back_on_steam_error(repos) -> None:
    first = _news(gid="1", title="7.42 Gameplay Patch", contents="old")
    service, steam, _ = _service(repos, news=[first])
    assert await service.check_and_prepare() is None  # seed

    async def broken(count: int = 30):
        raise ExternalAPIError("Steam", "down")

    steam.get_news = broken  # type: ignore[method-assign]
    state = await service.get_latest_state()
    assert state is not None and state.external_id == "1"


# ---------------------------------------------------------------------------
# extract_hero_changes
# ---------------------------------------------------------------------------


def _state_with_datafeed(version: str | None, datafeed: dict | None) -> PatchState:
    return PatchState(
        external_id="1",
        version=version,
        title="7.42a Gameplay Patch" if version else "Dota 2 Update - 12/7/2026",
        url="https://example.com/news",
        published_at=T0,
        content_hash="hash",
        updated_at=T0,
        datafeed_json=json.dumps(datafeed) if datafeed is not None else None,
    )


async def test_extract_hero_changes_from_stored_datafeed(repos) -> None:
    service, steam, datafeed_http = _service(repos, news=[])
    state = _state_with_datafeed("7.42a", DATAFEED)
    result = await service.extract_hero_changes(state, 2)
    assert result.datafeed_available is True
    assert result.version == "7.42a"
    assert result.changes.hero_notes
    assert datafeed_http.calls == []
    assert steam.news_calls == 0

    missing = await service.extract_hero_changes(state, 12345)
    assert missing.datafeed_available is True
    assert missing.changes.is_empty is True


async def test_extract_hero_changes_fetches_feed_when_no_json(repos) -> None:
    service, _, datafeed_http = _service(repos, news=[], datafeed={"7.42a": DATAFEED})
    state = _state_with_datafeed("7.42a", None)
    result = await service.extract_hero_changes(state, 2)
    assert result.datafeed_available is True
    assert result.changes.hero_notes
    assert datafeed_http.calls[0][1]["version"] == "7.42a"


async def test_extract_hero_changes_falls_back_to_latest_versioned_news(repos) -> None:
    hotfix = _news(gid="10", title="Dota 2 Update - 12/7/2026", date=1_772_000_900)
    versioned = _news(gid="9", title="7.42a Gameplay Patch", date=1_772_000_500)
    external = SteamNewsItem(
        gid="11",
        title="7.43 Gameplay Patch",
        url="https://example.com/ext",
        date=1_772_001_000,
        feedname="external",
        tags=[],
    )
    service, steam, datafeed_http = _service(
        repos, news=[hotfix, external, versioned], datafeed={"7.42a": DATAFEED}
    )
    state = _state_with_datafeed(None, None)
    result = await service.extract_hero_changes(state, 2)
    assert result.datafeed_available is True
    assert result.version == "7.42a"
    assert result.changes.hero_notes
    # Внешняя новость 7.43 и hotfix пропущены; datafeed запрошен для 7.42a.
    assert [call[1]["version"] for call in datafeed_http.calls] == ["7.42a"]


async def test_extract_hero_changes_no_datafeed_available(repos) -> None:
    service, _, _ = _service(repos, news=[], datafeed={})
    # datafeed-http по умолчанию вернёт {"success": True, ...} → доступен.
    # Проверим случай, когда datafeed явно None/неуспешен.
    service._datafeed_http.responses = {  # noqa: SLF001
        "7.42a": {"success": False},
    }
    state = _state_with_datafeed("7.42a", None)
    result = await service.extract_hero_changes(state, 2)
    assert result.datafeed_available is False
    assert result.changes.is_empty is True
    assert result.version is None


async def test_extract_hero_changes_version_from_datafeed_when_state_has_none(repos) -> None:
    service, _, _ = _service(repos, news=[])
    state = _state_with_datafeed(None, DATAFEED)
    result = await service.extract_hero_changes(state, 2)
    assert result.version == "7.42a"
    assert result.datafeed_available is True


async def test_patch_service_close_only_owned_http(repos) -> None:
    service, _, datafeed_http = _service(repos, news=[])
    await service.close()
    # Внешний datafeed_http сервис не закрывает.
    assert datafeed_http.closed is False

    owned = PatchService(
        steam=FakeSteam([]),  # type: ignore[arg-type]
        repository=repos.patches,
    )
    await owned.close()  # не должно бросать исключений


async def test_get_latest_state_none_when_empty(repos) -> None:
    service, _, _ = _service(repos, news=[])
    assert await service.get_latest_state() is None
