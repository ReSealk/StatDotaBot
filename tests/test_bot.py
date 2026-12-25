"""Тесты загрузки когов, дерева команд, error-handler и настроек."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio

from bot.main import DotaBot
from config import (
    MSG_API_UNAVAILABLE,
    MSG_GENERIC_ERROR,
    MSG_RATE_LIMIT,
    Settings,
)
from utils.errors import ExternalAPIError, RateLimitExceeded, UserError


@pytest_asyncio.fixture
async def bot(tmp_path):
    settings = Settings.from_env(
        {
            "DATABASE_PATH": str(tmp_path / "bot.sqlite3"),
            "PATCH_CHANNEL_ID": "123",
            "ADMIN_ROLE_ID": "456",
        },
        load_env_file=False,
    )
    instance = DotaBot(settings)
    await instance._init_services()  # noqa: SLF001

    async def _never_ready() -> None:
        # Без реального логина циклы не должны стартовать: ждём вечно,
        # а remove_cog отменит задачи.
        await asyncio.Event().wait()

    instance.wait_until_ready = _never_ready  # type: ignore[method-assign]
    for cog_cls in _cog_classes():
        await instance.add_cog(cog_cls(instance))
    yield instance
    for name in list(instance.cogs):
        await instance.remove_cog(name)
    for attr in ("patch_service", "llm", "stratz", "steam", "opendota"):
        service = getattr(instance, attr)
        if service is not None:
            await service.close()
    if instance.db is not None:
        await instance.db.close()
    await instance.http.close()


def _cog_classes():
    from bot.cogs import AssistantCog, GameCog, PatchesCog, StatsCog

    return (GameCog, StatsCog, PatchesCog, AssistantCog)


async def test_command_tree_structure(bot) -> None:
    from discord import app_commands

    commands = {command.name: command for command in bot.tree.get_commands()}
    assert set(commands) == {"game", "stats", "register", "patch", "timers", "draft", "item"}

    def group_map(name: str) -> dict[str, list[str]]:
        group = commands[name]
        assert isinstance(group, app_commands.Group)
        return {
            sub.name: [param.name for param in sub.parameters]
            for sub in group.commands
        }

    assert group_map("game") == {
        "start": [],
        "at": ["time"],
        "if": ["players"],
        "status": [],
        "cancel": [],
    }
    assert group_map("stats") == {
        "player": ["steam_id", "user", "matches"],
        "recent": ["user", "matches"],
        "hero": ["hero_name"],
        "match": ["match_id"],
        "compare": ["user1", "user2", "matches"],
    }
    assert group_map("patch") == {"latest": [], "hero": ["hero_name"]}
    assert group_map("timers") == {
        "show": [],
        "subscribe": ["channel"],
        "start": ["channel"],
        "stop": ["channel"],
    }
    assert [p.name for p in commands["register"].parameters] == ["steam_id_or_vanity"]
    assert [p.name for p in commands["draft"].parameters] == ["picks"]
    assert [p.name for p in commands["item"].parameters] == ["hero", "situation"]


class FakeResponse:
    def __init__(self, *, done: bool = False) -> None:
        self._done = done
        self.sent: list[dict] = []

    def is_done(self) -> bool:
        return self._done

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)
        self._done = True


class FakeFollowup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _interaction(*, done: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        command=SimpleNamespace(qualified_name="testcmd"),
        response=FakeResponse(done=done),
        followup=FakeFollowup(),
    )


class WrapperError(Exception):
    def __init__(self, original: BaseException) -> None:
        self.original = original


async def _run_error(bot, original: BaseException, *, done: bool = False):
    interaction = _interaction(done=done)
    await bot.on_app_command_error(interaction, WrapperError(original))  # type: ignore[arg-type]
    if done:
        return interaction.followup.sent
    return interaction.response.sent


async def test_error_handler_user_error(bot) -> None:
    sent = await _run_error(bot, UserError("Неверный ввод"))
    assert len(sent) == 1
    embed = sent[0]["embed"]
    assert embed.description == "Неверный ввод"
    assert "Ошибка" in embed.title
    assert sent[0]["ephemeral"] is True


async def test_command_tree_error_handler_is_wired(bot) -> None:
    """Ошибки слэш-команд должны доходить до on_app_command_error, а не тонуть в логе."""
    interaction = _interaction()
    await bot.tree.on_error(interaction, UserError("Не зарегистрирован"))  # type: ignore[arg-type]
    assert len(interaction.response.sent) == 1
    assert interaction.response.sent[0]["embed"].description == "Не зарегистрирован"
    assert interaction.response.sent[0]["ephemeral"] is True


async def test_stats_match_sends_png_and_paginated_menu(bot) -> None:
    from tests.test_match_report import HERO_NAMES, ITEM_NAMES, _match

    cog = bot.get_cog("StatsCog")
    assert cog is not None

    async def fake_get_match(match_id: int):
        assert match_id == 9070284784
        return _match()

    async def fake_hero_names():
        return HERO_NAMES

    async def fake_item_names():
        return ITEM_NAMES

    bot.opendota.get_match = fake_get_match  # type: ignore[method-assign]
    cog._hero_names = fake_hero_names  # type: ignore[method-assign]
    cog._item_names = fake_item_names  # type: ignore[method-assign]

    class FakeResponse:
        def __init__(self) -> None:
            self.deferred = False

        async def defer(self) -> None:
            self.deferred = True

    class FakeFollowup:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send(self, **kwargs):
            self.sent.append(kwargs)
            return SimpleNamespace(edit=lambda **_: None)

    interaction = SimpleNamespace(
        user=SimpleNamespace(id=111),
        response=FakeResponse(),
        followup=FakeFollowup(),
    )
    await cog.stats_match.callback(cog, interaction, 9070284784)  # type: ignore[arg-type]
    assert interaction.response.deferred is True
    assert len(interaction.followup.sent) == 1
    sent = interaction.followup.sent[0]
    assert sent["file"].filename == "match_9070284784.png"
    assert sent["embed"].image.url == "attachment://match_9070284784.png"
    assert sent["view"] is not None
    assert len(sent["view"].pages) >= 2


async def test_error_handler_rate_limit(bot) -> None:
    sent = await _run_error(bot, RateLimitExceeded("OpenDota", 90.4), done=True)
    assert len(sent) == 1
    assert sent[0]["embed"].description == MSG_RATE_LIMIT.format(seconds="2 мин.")


async def test_error_handler_external_api(bot) -> None:
    sent = await _run_error(
        bot, ExternalAPIError("OpenDota", "boom", status=500, user_message="Игрок не найден")
    )
    assert sent[0]["embed"].description == "Игрок не найден"

    sent2 = await _run_error(bot, ExternalAPIError("OpenDota", "boom", status=500))
    assert sent2[0]["embed"].description == MSG_API_UNAVAILABLE.format(service="OpenDota")


async def test_error_handler_generic_and_nested(bot) -> None:
    sent = await _run_error(bot, ValueError("internal secret"))
    assert sent[0]["embed"].description == MSG_GENERIC_ERROR

    # Вложенный original разворачивается до UserError.
    nested = WrapperError(WrapperError(UserError("Глубокая ошибка")))
    sent2 = await _run_error(bot, nested)
    assert sent2[0]["embed"].description == "Глубокая ошибка"


def test_settings_resolves_relative_database_path() -> None:
    from config import PROJECT_ROOT

    relative = Settings.from_env(
        {"DATABASE_PATH": "data/custom.sqlite3"}, load_env_file=False
    )
    assert relative.database_path == PROJECT_ROOT / "data/custom.sqlite3"
    assert relative.database_path.is_absolute()

    default = Settings.from_env({}, load_env_file=False)
    assert default.database_path == PROJECT_ROOT / "data/dotabot.sqlite3"


def test_settings_from_env_defaults_and_validation(tmp_path) -> None:
    settings = Settings.from_env(
        {"DATABASE_PATH": str(tmp_path / "x.sqlite3")}, load_env_file=False
    )
    assert settings.discord_token == ""
    assert settings.patch_channel_id is None
    assert settings.opendota_rpm == 60
    assert settings.opendota_daily_limit == 2000
    assert settings.tzinfo.key == "Europe/Moscow"
    with pytest.raises(ValueError):
        settings.validate()


def test_settings_from_env_with_values() -> None:
    settings = Settings.from_env(
        {
            "DISCORD_TOKEN": "token-value",
            "OPENDOTA_API_KEY": "od-key",
            "PATCH_CHANNEL_ID": "123456",
            "ADMIN_ROLE_ID": "654321",
            "ADMIN_USER_ID": "987654321",
            "TIMEZONE": "UTC",
            "LLM_API_KEY": "llm-key",
            "PATCH_NOTIFY_ON_FIRST_RUN": "true",
            "HTTP_MAX_ATTEMPTS": "5",
            "OPENDOTA_RPM": "100",
        },
        load_env_file=False,
    )
    settings.validate()
    assert settings.opendota_rpm == 100
    assert settings.opendota_daily_limit == 50000
    assert settings.patch_channel_id == 123456
    assert settings.admin_role_id == 654321
    assert settings.admin_user_id == 987654321
    assert settings.patch_notify_on_first_run is True
    assert settings.http_max_attempts == 5
    assert settings.tzinfo.key == "UTC"


@pytest.mark.parametrize(
    ("env", "message_part"),
    [
        ({"DISCORD_TOKEN": "x", "PATCH_CHANNEL_ID": "abc"}, "PATCH_CHANNEL_ID"),
        ({"DISCORD_TOKEN": "x", "ADMIN_ROLE_ID": "-1"}, "ADMIN_ROLE_ID"),
        ({"DISCORD_TOKEN": "x", "ADMIN_USER_ID": "0"}, "ADMIN_USER_ID"),
        ({"DISCORD_TOKEN": "x", "TIMEZONE": "Mars/Olympus"}, "TIMEZONE"),
    ],
)
def test_settings_invalid_values(env: dict[str, str], message_part: str) -> None:
    with pytest.raises(ValueError) as exc_info:
        Settings.from_env(env, load_env_file=False).validate()
    assert message_part in str(exc_info.value)
