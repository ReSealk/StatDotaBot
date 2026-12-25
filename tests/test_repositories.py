"""Тесты репозиториев SQLite."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from models.game import GameStatus
from models.patches import PatchState

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Регистрации
# ---------------------------------------------------------------------------


async def test_registration_upsert_and_lookup(repos) -> None:
    reg = await repos.registrations.upsert(
        guild_id=100,
        discord_user_id=1,
        steam_account_id=86745912,
        persona_name="Arteezy",
        steam_id64="76561198047011640",
        now=T0,
    )
    assert reg.guild_id == 100
    assert reg.created_at == T0
    assert reg.updated_at == T0

    updated = await repos.registrations.upsert(
        guild_id=100,
        discord_user_id=1,
        steam_account_id=999,
        persona_name="New Name",
        now=T0 + timedelta(hours=1),
    )
    assert updated.steam_account_id == 999
    assert updated.persona_name == "New Name"
    assert updated.created_at == T0
    assert updated.updated_at == T0 + timedelta(hours=1)
    assert await repos.registrations.get_by_discord(100, 1) == updated
    assert await repos.registrations.get_by_steam(100, 999) == updated
    assert await repos.registrations.get_by_steam(100, 86745912) is None
    assert await repos.registrations.get_by_discord(200, 1) is None


async def test_registration_steam_unique_per_guild(repos) -> None:
    await repos.registrations.upsert(
        guild_id=100, discord_user_id=1, steam_account_id=555, persona_name="A", now=T0
    )
    with pytest.raises(sqlite3.IntegrityError):
        await repos.registrations.upsert(
            guild_id=100, discord_user_id=2, steam_account_id=555, persona_name="B", now=T0
        )
    # В другом guild тот же Steam допустим; в ЛС (guild_id=0) — отдельное пространство.
    await repos.registrations.upsert(
        guild_id=200, discord_user_id=2, steam_account_id=555, persona_name="B", now=T0
    )
    await repos.registrations.upsert(
        guild_id=0, discord_user_id=2, steam_account_id=555, persona_name="B", now=T0
    )


async def test_registration_delete(repos) -> None:
    await repos.registrations.upsert(
        guild_id=100, discord_user_id=1, steam_account_id=555, persona_name="A", now=T0
    )
    assert await repos.registrations.delete(100, 1) is True
    assert await repos.registrations.delete(100, 1) is False
    assert await repos.registrations.get_by_discord(100, 1) is None


# ---------------------------------------------------------------------------
# Сборы
# ---------------------------------------------------------------------------


async def test_game_create_and_participants(repos) -> None:
    game = await repos.games.create(
        guild_id=100,
        channel_id=200,
        host_id=1,
        min_players=5,
        now=T0,
    )
    assert game.status == GameStatus.OPEN
    assert game.scheduled_at is None
    assert game.reminded_10m is False and game.reminded_start is False
    assert await repos.games.get_open_for_channel(100, 200) == game
    assert await repos.games.get_open_for_channel(100, 999) is None
    assert await repos.games.list_open() == [game]

    assert await repos.games.add_participant(game.id, 1, now=T0) is True
    assert await repos.games.add_participant(game.id, 1, now=T0) is False
    assert await repos.games.add_participant(game.id, 2, now=T0 + timedelta(seconds=1)) is True
    assert await repos.games.list_participant_ids(game.id) == [1, 2]
    assert await repos.games.count_participants(game.id) == 2

    assert await repos.games.remove_participant(game.id, 2) is True
    assert await repos.games.remove_participant(game.id, 2) is False
    assert await repos.games.count_participants(game.id) == 1


async def test_game_one_open_per_channel(repos) -> None:
    first = await repos.games.create(
        guild_id=100, channel_id=200, host_id=1, min_players=5, now=T0
    )
    with pytest.raises(sqlite3.IntegrityError):
        await repos.games.create(guild_id=100, channel_id=200, host_id=2, min_players=5, now=T0)
    # Другой канал или другой guild — можно.
    await repos.games.create(guild_id=100, channel_id=201, host_id=1, min_players=5, now=T0)
    await repos.games.create(guild_id=101, channel_id=200, host_id=1, min_players=5, now=T0)

    assert await repos.games.transition_status(first.id, GameStatus.CANCELLED, now=T0) is True
    assert await repos.games.transition_status(first.id, GameStatus.CANCELLED, now=T0) is False
    # После отмены можно создать новый сбор в том же канале.
    second = await repos.games.create(
        guild_id=100, channel_id=200, host_id=3, min_players=5, now=T0
    )
    assert second.id != first.id
    assert await repos.games.get_open_for_channel(100, 200) == second


async def test_game_terminal_statuses_and_participant_guard(repos) -> None:
    game = await repos.games.create(
        guild_id=100, channel_id=200, host_id=1, min_players=5, now=T0
    )
    assert (
        await repos.games.transition_status(
            game.id, GameStatus.STARTED, expected=GameStatus.CANCELLED, now=T0
        )
        is False
    )
    assert await repos.games.transition_status(game.id, GameStatus.STARTED, now=T0) is True
    started = await repos.games.get(game.id)
    assert started is not None and started.status == GameStatus.STARTED
    assert await repos.games.add_participant(game.id, 5) is False
    assert await repos.games.add_participant(game.id, 1) is False
    assert await repos.games.remove_participant(game.id, 1) is False
    assert await repos.games.list_open() == []


async def test_game_schedule_resets_reminders(repos) -> None:
    scheduled = T0 + timedelta(minutes=30)
    game = await repos.games.create(
        guild_id=100,
        channel_id=200,
        host_id=1,
        min_players=5,
        scheduled_at=scheduled,
        now=T0,
    )
    assert game.scheduled_at == scheduled
    assert await repos.games.mark_reminder(game.id, "10m", now=T0) is True
    assert await repos.games.mark_reminder(game.id, "10m", now=T0) is False
    fresh = await repos.games.get(game.id)
    assert fresh is not None and fresh.reminded_10m is True and fresh.reminded_start is False

    new_time = T0 + timedelta(hours=2)
    assert await repos.games.set_scheduled_at(game.id, new_time, now=T0) is True
    fresh = await repos.games.get(game.id)
    assert fresh is not None
    assert fresh.scheduled_at == new_time
    assert fresh.reminded_10m is False and fresh.reminded_start is False

    # После старта раннее напоминание не сработает.
    assert await repos.games.mark_reminder(game.id, "start", now=T0) is True
    fresh = await repos.games.get(game.id)
    assert fresh is not None and fresh.reminded_start is True and fresh.reminded_10m is True
    assert await repos.games.mark_reminder(game.id, "10m", now=T0) is False
    assert await repos.games.mark_reminder(game.id, "start", now=T0) is False
    with pytest.raises(ValueError):
        await repos.games.mark_reminder(game.id, "unknown")


async def test_game_min_players_message_and_delete_cascade(repos) -> None:
    game = await repos.games.create(
        guild_id=100, channel_id=200, host_id=1, min_players=5, now=T0
    )
    assert await repos.games.set_min_players(game.id, 7, now=T0) is True
    assert (await repos.games.get(game.id)).min_players == 7
    await repos.games.set_message_id(game.id, 777)
    assert (await repos.games.get(game.id)).message_id == 777
    await repos.games.add_participant(game.id, 1)
    assert await repos.games.delete(game.id) is True
    assert await repos.games.get(game.id) is None
    assert await repos.games.count_participants(game.id) == 0
    assert await repos.games.set_min_players(game.id, 6) is False


# ---------------------------------------------------------------------------
# Кэш
# ---------------------------------------------------------------------------


async def test_cache_ttl(repos) -> None:
    await repos.cache.set("key", '{"a": 1}', ttl_seconds=300, now=T0)
    assert await repos.cache.get("key", now=T0 + timedelta(seconds=299)) == '{"a": 1}'
    assert await repos.cache.get("key", now=T0 + timedelta(seconds=300)) is None
    assert await repos.cache.get("key", now=T0) is None  # протухшая запись удалена

    await repos.cache.set("key", "v1", ttl_seconds=100, now=T0)
    await repos.cache.set("key", "v2", ttl_seconds=100, now=T0)
    assert await repos.cache.get("key", now=T0 + timedelta(seconds=1)) == "v2"
    await repos.cache.delete("key")
    assert await repos.cache.get("key", now=T0) is None
    with pytest.raises(ValueError):
        await repos.cache.set("bad", "x", ttl_seconds=0)


async def test_cache_clear_expired(repos) -> None:
    await repos.cache.set("old", "x", ttl_seconds=10, now=T0)
    await repos.cache.set("fresh", "y", ttl_seconds=1000, now=T0)
    removed = await repos.cache.clear_expired(now=T0 + timedelta(seconds=20))
    assert removed == 1
    assert await repos.cache.get("old", now=T0 + timedelta(seconds=20)) is None
    assert await repos.cache.get("fresh", now=T0 + timedelta(seconds=20)) == "y"


# ---------------------------------------------------------------------------
# Патчи
# ---------------------------------------------------------------------------


async def test_patch_state_save_and_update(repos) -> None:
    state = PatchState(
        external_id="gid-1",
        version="7.42a",
        title="7.42a Gameplay Patch",
        url="https://example.com/patch",
        published_at=T0,
        content_hash="hash1",
        summary="short summary",
        raw_content="raw text",
        datafeed_json='{"heroes": []}',
        updated_at=T0,
    )
    assert await repos.patches.get_state() is None
    await repos.patches.save_state(state)
    loaded = await repos.patches.get_state()
    assert loaded == state
    assert loaded.published_at.tzinfo == UTC

    updated = state.model_copy(update={"content_hash": "hash2", "summary": "new", "version": None})
    await repos.patches.save_state(updated)
    loaded = await repos.patches.get_state()
    assert loaded is not None
    assert loaded.content_hash == "hash2"
    assert loaded.summary == "new"
    assert loaded.version is None
    assert await repos.patches.get_state("other_source") is None


# ---------------------------------------------------------------------------
# Таймеры
# ---------------------------------------------------------------------------


async def test_timer_subscribe_start_stop(repos) -> None:
    sub = await repos.timers.subscribe(channel_id=200, guild_id=100, user_id=1, now=T0)
    assert sub.active is False
    assert sub.started_by is None
    assert sub.created_at == T0
    assert await repos.timers.list_active() == []

    started_at = T0
    first_reminder = T0 + timedelta(seconds=105)
    started = await repos.timers.start(
        channel_id=200,
        guild_id=100,
        user_id=1,
        started_at=started_at,
        next_reminder_at=first_reminder,
        now=T0,
    )
    assert started.active is True
    assert started.started_by == 1
    assert started.started_at == started_at
    assert started.next_reminder_at == first_reminder
    assert await repos.timers.list_active() == [started]

    # Повторная подписка не сбрасывает активный таймер.
    resubscribed = await repos.timers.subscribe(
        channel_id=200, guild_id=100, user_id=2, now=T0 + timedelta(seconds=5)
    )
    assert resubscribed.active is True
    assert resubscribed.started_by == 1
    assert resubscribed.subscribed_by == 2

    next_at = first_reminder + timedelta(seconds=120)
    assert await repos.timers.set_next_reminder(200, next_at, now=T0) is True
    assert (await repos.timers.get(200)).next_reminder_at == next_at

    assert await repos.timers.stop(200) is True
    assert await repos.timers.stop(200) is False
    stopped = await repos.timers.get(200)
    assert stopped is not None and stopped.active is False
    assert stopped.next_reminder_at is None

    # Перезапуск другим пользователем обновляет владельца и якорь.
    restarted = await repos.timers.start(
        channel_id=200,
        guild_id=100,
        user_id=3,
        started_at=T0 + timedelta(minutes=10),
        next_reminder_at=T0 + timedelta(minutes=11, seconds=45),
    )
    assert restarted.active is True and restarted.started_by == 3
    assert await repos.timers.set_next_reminder(999, next_at) is False


async def test_db_persists_between_connections(tmp_path) -> None:
    from db.database import Database
    from db.repositories import GameRepository

    path = tmp_path / "persist.sqlite3"
    first = Database(path)
    await first.connect()
    game = await GameRepository(first).create(
        guild_id=1, channel_id=2, host_id=3, min_players=5, scheduled_at=T0
    )
    await first.close()

    second = Database(path)
    await second.connect()
    try:
        loaded = await GameRepository(second).get(game.id)
        assert loaded is not None
        assert loaded.scheduled_at == T0
        assert loaded.host_id == 3
    finally:
        await second.close()
