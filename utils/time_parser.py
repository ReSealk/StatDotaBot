"""Парсер времени для команды `/game at` и `/game start`.

Поддерживаются:
- относительное время: `in 1h`, `in 30m`, `in 1h 30m`, `in 90m`, `через 1ч 30м`;
- абсолютное время: `9pm`, `9:30 pm`, `21:30`, `09:05`.

Абсолютное время интерпретируется в часовом поясе пользователя (по умолчанию
`TIMEZONE` из конфигурации). Если время уже прошло сегодня, выбираются
следующие сутки. Возвращается всегда-aware `datetime` в UTC.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from config import DEFAULT_TIMEZONE


class TimeParseError(ValueError):
    """Не удалось разобрать время."""


_RELATIVE_PREFIX_RE = re.compile(r"^in\s+(?P<body>.+)$", re.IGNORECASE)
_RELATIVE_PREFIX_RU_RE = re.compile(r"^через\s+(?P<body>.+)$", re.IGNORECASE)
_RELATIVE_TOKEN_RE = re.compile(
    r"(?P<amount>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>hours?|hrs?|h|часа?|часов|ч|minutes?|mins?|m|минут[аы]?|мин|м)(?![a-zа-я])",
    re.IGNORECASE,
)
_RELATIVE_SEPARATORS_RE = re.compile(r"^(?:\s|,|и|and)*$", re.IGNORECASE)

_CLOCK_RE = re.compile(
    r"^(?P<hour>\d{1,2})"
    r"(?::(?P<minute>\d{2}))?"
    r"\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?$",
    re.IGNORECASE,
)


def _ensure_aware_utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _parse_relative(body: str, now_utc: datetime) -> datetime:
    total_seconds = 0.0
    position = 0
    tokens = 0
    for match in _RELATIVE_TOKEN_RE.finditer(body):
        between = body[position : match.start()]
        if not _RELATIVE_SEPARATORS_RE.match(between):
            raise TimeParseError(
                "Не понимаю относительное время. Примеры: `in 1h`, `in 1h 30m`, `in 45m`."
            )
        amount = float(match.group("amount").replace(",", "."))
        unit = match.group("unit").lower()
        if unit.startswith(("h", "ч")):
            total_seconds += amount * 3600
        else:
            total_seconds += amount * 60
        position = match.end()
        tokens += 1

    tail = body[position:]
    if tokens == 0 or not _RELATIVE_SEPARATORS_RE.match(tail):
        raise TimeParseError(
            "Не понимаю относительное время. Примеры: `in 1h`, `in 1h 30m`, `in 45m`."
        )
    if total_seconds <= 0:
        raise TimeParseError("Время должно быть в будущем.")
    return (now_utc + timedelta(seconds=total_seconds)).replace(microsecond=0)


def _parse_absolute(spec: str, now_utc: datetime, tz: ZoneInfo) -> datetime:
    match = _CLOCK_RE.match(spec)
    if not match:
        raise TimeParseError(
            "Не понимаю время. Примеры: `9pm`, `9:30pm`, `21:30`, `in 1h`, `in 30m`."
        )

    hour = int(match.group("hour"))
    minute_raw = match.group("minute")
    ampm = match.group("ampm")
    if minute_raw is None and ampm is None:
        raise TimeParseError(
            "Укажите минуты (`21:30`) или AM/PM (`9pm`). Примеры: `9pm`, `21:30`."
        )
    minute = int(minute_raw) if minute_raw is not None else 0
    if not 0 <= minute <= 59:
        raise TimeParseError("Минуты должны быть в диапазоне 00–59.")

    if ampm:
        ampm_clean = ampm.lower().replace(".", "")
        if not 1 <= hour <= 12:
            raise TimeParseError("Для времени с AM/PM часы должны быть от 1 до 12.")
        is_pm = ampm_clean == "pm"
        if hour == 12:
            hour = 12 if is_pm else 0
        elif is_pm:
            hour += 12
    elif not 0 <= hour <= 23:
        raise TimeParseError("Часы должны быть в диапазоне 00–23.")

    local_now = now_utc.astimezone(tz)
    target_local = local_now.replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if target_local <= local_now:
        target_local += timedelta(days=1)
    return target_local.astimezone(timezone.utc)


def parse_time_spec(
    spec: str,
    *,
    now: datetime | None = None,
    tz: str | ZoneInfo = DEFAULT_TIMEZONE,
) -> datetime:
    """Парсит строку времени и возвращает aware `datetime` в UTC.

    Args:
        spec: пользовательская строка (`9pm`, `in 1h`, `21:30`, ...).
        now: опорный момент (для тестов); по умолчанию текущее UTC-время.
        tz: часовой пояс для абсолютного времени.

    Raises:
        TimeParseError: если строку не удалось разобрать.
    """
    if not isinstance(spec, str) or not spec.strip():
        raise TimeParseError("Пустое время. Примеры: `9pm`, `21:30`, `in 1h`.")
    cleaned = " ".join(spec.strip().split())
    now_utc = _ensure_aware_utc(now)

    relative_match = _RELATIVE_PREFIX_RE.match(cleaned) or _RELATIVE_PREFIX_RU_RE.match(cleaned)
    if relative_match:
        return _parse_relative(relative_match.group("body").strip(), now_utc)

    zone = tz if isinstance(tz, ZoneInfo) else ZoneInfo(tz)
    return _parse_absolute(cleaned, now_utc, zone)
