"""Тесты парсера времени `/game at`."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from utils.time_parser import TimeParseError, parse_time_spec

UTC = timezone.utc
NOW = datetime(2026, 3, 10, 18, 0, tzinfo=UTC)  # 21:00 в Europe/Moscow
MSK = "Europe/Moscow"


def test_relative_hours_and_minutes() -> None:
    assert parse_time_spec("in 1h", now=NOW) == NOW + timedelta(hours=1)
    assert parse_time_spec("in 30m", now=NOW) == NOW + timedelta(minutes=30)
    assert parse_time_spec("in 1h 30m", now=NOW) == NOW + timedelta(hours=1, minutes=30)
    assert parse_time_spec("in 1h30m", now=NOW) == NOW + timedelta(hours=1, minutes=30)
    assert parse_time_spec("in 90m", now=NOW) == NOW + timedelta(minutes=90)
    assert parse_time_spec("in 1,5h", now=NOW) == NOW + timedelta(hours=1, minutes=30)
    assert parse_time_spec("через 2ч 15м", now=NOW) == NOW + timedelta(hours=2, minutes=15)
    assert parse_time_spec("через 45 минут", now=NOW) == NOW + timedelta(minutes=45)


def test_relative_is_returned_as_aware_utc() -> None:
    result = parse_time_spec("in 1h", now=NOW)
    assert result.tzinfo is timezone.utc
    assert result.utcoffset() == timedelta(0)


def test_absolute_same_day_in_user_timezone() -> None:
    # 21:30 МСК = 18:30 UTC того же дня.
    assert parse_time_spec("21:30", now=NOW, tz=MSK) == datetime(2026, 3, 10, 18, 30, tzinfo=UTC)
    assert parse_time_spec("9:30 pm", now=NOW, tz=MSK) == datetime(2026, 3, 10, 18, 30, tzinfo=UTC)
    assert parse_time_spec("9:30pm", now=NOW, tz=MSK) == datetime(2026, 3, 10, 18, 30, tzinfo=UTC)


def test_absolute_past_time_rolls_to_tomorrow() -> None:
    # Сейчас 21:00 МСК; 9:05 уже прошло → завтра 9:05 МСК = 06:05 UTC.
    assert parse_time_spec("09:05", now=NOW, tz=MSK) == datetime(2026, 3, 11, 6, 5, tzinfo=UTC)
    # 9pm ровно равно текущему моменту → тоже переносится на завтра.
    assert parse_time_spec("9pm", now=NOW, tz=MSK) == datetime(2026, 3, 11, 18, 0, tzinfo=UTC)
    assert parse_time_spec("10pm", now=NOW, tz=MSK) == datetime(2026, 3, 10, 19, 0, tzinfo=UTC)


def test_absolute_am_pm_edge_cases() -> None:
    # 12am = полночь: 00:00 МСК 10 марта уже прошло (сейчас 21:00) → 00:00 МСК 11 марта = 21:00 UTC 10 марта.
    assert parse_time_spec("12am", now=NOW, tz=MSK) == datetime(2026, 3, 10, 21, 0, tzinfo=UTC)
    # 12pm = полдень (в прошлом относительно 21:00 → завтра 12:00 МСК = 09:00 UTC).
    assert parse_time_spec("12pm", now=NOW, tz=MSK) == datetime(2026, 3, 11, 9, 0, tzinfo=UTC)


def test_naive_now_is_treated_as_utc() -> None:
    naive = datetime(2026, 3, 10, 18, 0)
    result = parse_time_spec("in 1h", now=naive)
    assert result == datetime(2026, 3, 10, 19, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "spec",
    [
        "",
        "   ",
        "abc",
        "25:00",
        "12:60",
        "13pm",
        "0pm",
        "21",
        "in 0m",
        "in -1h",
        "in 1h foo",
        "in",
        "in 1ч foo",
    ],
)
def test_invalid_specs_raise(spec: str) -> None:
    with pytest.raises(TimeParseError):
        parse_time_spec(spec, now=NOW)


def test_timezone_object_is_supported() -> None:
    from zoneinfo import ZoneInfo

    result = parse_time_spec("21:30", now=NOW, tz=ZoneInfo(MSK))
    assert result == datetime(2026, 3, 10, 18, 30, tzinfo=UTC)
