"""Вспомогательные функции репозиториев для работы с UTC-временем."""

from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Текущее aware-время в UTC."""
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    """Сериализует datetime в UTC ISO-8601 (naive считается UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    """Парсит ISO-8601 из БД в aware UTC."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
