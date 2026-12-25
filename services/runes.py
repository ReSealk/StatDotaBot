"""Чистая логика таймеров рун: какие руны спавнятся в игровую минуту.

Расписание (актуальное для Dota 2 в 2026 году):
- 2:00 — Water Rune;
- 4:00 — Water Rune + Bounty Rune;
- 6:00 — первый Power Rune, далее каждые 2:00;
- Bounty Rune — каждые 4:00, начиная с 4:00 (плюс 4 стартовые на 0:00).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from config import (
    RUNE_BOUNTY,
    RUNE_POWER,
    RUNE_WATER,
    TIMER_BOUNTY_FIRST_MINUTE,
    TIMER_BOUNTY_INTERVAL_MINUTES,
    TIMER_POWER_FIRST_MINUTE,
    TIMER_POWER_INTERVAL_MINUTES,
    TIMER_REMINDER_CLOCK_FORMAT,
    TIMER_REMINDER_LEAD_SECONDS,
    TIMER_REMINDER_TEMPLATE,
    TIMER_RUNE_INTERVAL_SECONDS,
    TIMER_SKIP_STALE_SECONDS,
    TIMER_WATER_MINUTES,
)


def runes_for_minute(game_minute: int) -> tuple[str, ...]:
    """Возвращает названия рун, спавнящихся в указанную игровую минуту."""
    runes: list[str] = []
    if game_minute in TIMER_WATER_MINUTES:
        runes.append(RUNE_WATER)
    if game_minute >= TIMER_POWER_FIRST_MINUTE and (
        (game_minute - TIMER_POWER_FIRST_MINUTE) % TIMER_POWER_INTERVAL_MINUTES == 0
    ):
        runes.append(RUNE_POWER)
    if game_minute >= TIMER_BOUNTY_FIRST_MINUTE and (
        (game_minute - TIMER_BOUNTY_FIRST_MINUTE) % TIMER_BOUNTY_INTERVAL_MINUTES == 0
    ):
        runes.append(RUNE_BOUNTY)
    return tuple(runes)


def format_game_clock(game_minute: int) -> str:
    """Форматирует игровую минуту как `M:00`."""
    return TIMER_REMINDER_CLOCK_FORMAT.format(minutes=game_minute)


def describe_rune_spawn(game_minute: int) -> str:
    """Текстовая строка рун для данной минуты (например, `Water Rune и Bounty Rune`)."""
    runes = runes_for_minute(game_minute)
    if not runes:
        return "нет рун"
    if len(runes) == 1:
        return runes[0]
    return ", ".join(runes[:-1]) + " и " + runes[-1]


def reminder_game_minute(next_reminder_at: datetime, started_at: datetime) -> int:
    """Вычисляет игровую минуту спавна для момента напоминания.

    Напоминание приходит за 15 секунд до спавна, поэтому к моменту напоминания
    добавляется `TIMER_REMINDER_LEAD_SECONDS`.
    """
    spawn_at = next_reminder_at + timedelta(seconds=TIMER_REMINDER_LEAD_SECONDS)
    elapsed = max(0.0, (spawn_at - started_at).total_seconds())
    minutes = int(round(elapsed / 60.0))
    return max(2, minutes)


def build_timer_reminder_text(next_reminder_at: datetime, started_at: datetime) -> str:
    """Готовый текст напоминания, например `⏳ Через 15 секунд — **2:00**: Water Rune`."""
    minute = reminder_game_minute(next_reminder_at, started_at)
    return TIMER_REMINDER_TEMPLATE.format(
        clock=format_game_clock(minute),
        runes=describe_rune_spawn(minute),
    )


def advance_next_reminder(next_reminder_at: datetime, now: datetime) -> datetime:
    """Сдвигает момент следующего напоминания вперёд, пока он не станет позже `now`.

    Используется после отправки и при пропуске устаревших тиков (бот был выключен).
    """
    interval = timedelta(seconds=TIMER_RUNE_INTERVAL_SECONDS)
    candidate = next_reminder_at + interval
    if candidate > now:
        return candidate
    delta = (now - candidate).total_seconds()
    steps = int(delta // TIMER_RUNE_INTERVAL_SECONDS) + 1
    return candidate + interval * steps


def is_stale(next_reminder_at: datetime, now: datetime) -> bool:
    """Просрочен ли тик сильнее допустимого (тогда напоминание не отправляется)."""
    return (now - next_reminder_at).total_seconds() > TIMER_SKIP_STALE_SECONDS


def plan_timer_tick(
    next_reminder_at: datetime,
    started_at: datetime,
    now: datetime,
) -> tuple[bool, str | None, datetime]:
    """Решает, что делать с активным таймером в текущем тике.

    Возвращает `(send, text, new_next_reminder_at)`:
    - если время ещё не пришло — `(False, None, next_reminder_at)`;
    - если тик просрочен больше чем на `TIMER_SKIP_STALE_SECONDS` — не отправляем,
      но сдвигаем следующий момент в будущее (без спама);
    - иначе — отправляем напоминание и переносим следующий момент на +2 минуты
      (или дальше, если тик всё же оказался в прошлом).
    """
    if next_reminder_at > now:
        return False, None, next_reminder_at
    if is_stale(next_reminder_at, now):
        return False, None, advance_next_reminder(next_reminder_at, now)
    text = build_timer_reminder_text(next_reminder_at, started_at)
    new_next = advance_next_reminder(next_reminder_at, now)
    return True, text, new_next
