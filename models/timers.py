"""Модель подписки на напоминания о рунах."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TimerChannel(BaseModel):
    """Канал, подписанный на напоминания, и состояние таймера."""

    model_config = ConfigDict(from_attributes=True)

    channel_id: int
    guild_id: int
    subscribed_by: int
    active: bool = False
    started_by: int | None = None
    started_at: datetime | None = None
    next_reminder_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
