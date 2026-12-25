"""Тесты расписания рун и планировщика напоминаний."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from config import RUNE_BOUNTY, RUNE_POWER, RUNE_WATER, TIMER_RUNE_INTERVAL_SECONDS
from services.runes import (
    advance_next_reminder,
    build_timer_reminder_text,
    describe_rune_spawn,
    plan_timer_tick,
    reminder_game_minute,
    runes_for_minute,
)

UTC = timezone.utc
STARTED = datetime(2026, 5, 1, 18, 0, 0, tzinfo=UTC)


def test_runes_for_minute_schedule() -> None:
    assert runes_for_minute(0) == ()
    assert runes_for_minute(1) == ()
    assert runes_for_minute(2) == (RUNE_WATER,)
    assert runes_for_minute(3) == ()
    assert runes_for_minute(4) == (RUNE_WATER, RUNE_BOUNTY)
    assert runes_for_minute(5) == ()
    assert runes_for_minute(6) == (RUNE_POWER,)
    assert runes_for_minute(8) == (RUNE_POWER, RUNE_BOUNTY)
    assert runes_for_minute(10) == (RUNE_POWER,)
    assert runes_for_minute(12) == (RUNE_POWER, RUNE_BOUNTY)
    assert runes_for_minute(13) == ()
    assert runes_for_minute(14) == (RUNE_POWER,)


def test_describe_rune_spawn() -> None:
    assert describe_rune_spawn(2) == RUNE_WATER
    assert describe_rune_spawn(4) == f"{RUNE_WATER} и {RUNE_BOUNTY}"
    assert describe_rune_spawn(6) == RUNE_POWER
    assert describe_rune_spawn(8) == f"{RUNE_POWER} и {RUNE_BOUNTY}"
    assert describe_rune_spawn(7) == "нет рун"


def test_reminder_minute_and_text_sequence() -> None:
    first = STARTED + timedelta(seconds=105)
    assert reminder_game_minute(first, STARTED) == 2
    assert build_timer_reminder_text(first, STARTED) == "⏳ Через 15 секунд — **2:00**: Water Rune"

    second = first + timedelta(seconds=TIMER_RUNE_INTERVAL_SECONDS)
    assert reminder_game_minute(second, STARTED) == 4
    assert "4:00" in build_timer_reminder_text(second, STARTED)
    assert "Water Rune и Bounty Rune" in build_timer_reminder_text(second, STARTED)

    third = second + timedelta(seconds=TIMER_RUNE_INTERVAL_SECONDS)
    assert reminder_game_minute(third, STARTED) == 6
    assert "6:00" in build_timer_reminder_text(third, STARTED)
    assert "Power Rune" in build_timer_reminder_text(third, STARTED)

    fourth = third + timedelta(seconds=TIMER_RUNE_INTERVAL_SECONDS)
    assert reminder_game_minute(fourth, STARTED) == 8
    assert "Power Rune и Bounty Rune" in build_timer_reminder_text(fourth, STARTED)


def test_advance_next_reminder_regular_and_after_downtime() -> None:
    next_at = STARTED + timedelta(seconds=105)
    # Ровно в момент тика → следующий через 2 минуты.
    assert advance_next_reminder(next_at, next_at) == next_at + timedelta(seconds=120)
    # Небольшое опоздание (80 секунд) → всё ещё следующий тик.
    assert advance_next_reminder(next_at, next_at + timedelta(seconds=80)) == next_at + timedelta(seconds=120)
    # Долгий простой: 1000 секунд после старта.
    now = STARTED + timedelta(seconds=1000)
    advanced = advance_next_reminder(next_at, now)
    assert advanced > now
    assert (advanced - next_at) % timedelta(seconds=120) == timedelta(0)
    assert advanced - next_at == timedelta(seconds=120 * 8)


def test_plan_timer_tick_before_due() -> None:
    next_at = STARTED + timedelta(seconds=105)
    now = STARTED + timedelta(seconds=50)
    send, text, new_next = plan_timer_tick(next_at, STARTED, now)
    assert send is False and text is None and new_next == next_at


def test_plan_timer_tick_due_sends_and_advances() -> None:
    next_at = STARTED + timedelta(seconds=105)
    send, text, new_next = plan_timer_tick(next_at, STARTED, next_at + timedelta(seconds=20))
    assert send is True
    assert text is not None and "2:00" in text and "Water Rune" in text
    assert new_next == next_at + timedelta(seconds=120)


def test_plan_timer_tick_stale_skips_without_spam() -> None:
    next_at = STARTED + timedelta(seconds=105)
    now = next_at + timedelta(seconds=91)
    send, text, new_next = plan_timer_tick(next_at, STARTED, now)
    assert send is False and text is None
    assert new_next > now
    assert (new_next - next_at) % timedelta(seconds=120) == timedelta(0)
    # Через 90 секунд — ещё не stale, отправляем.
    send2, text2, _ = plan_timer_tick(next_at, STARTED, next_at + timedelta(seconds=90))
    assert send2 is True and text2 is not None
