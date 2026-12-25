"""Модели сбора на игру."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class GameStatus(StrEnum):
    """Статусы сбора."""

    OPEN = "open"
    STARTED = "started"
    CANCELLED = "cancelled"


class Game(BaseModel):
    """Активный или завершённый сбор на игру."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    guild_id: int
    channel_id: int
    message_id: int | None = None
    host_id: int
    title: str
    scheduled_at: datetime | None = None
    min_players: int = 5
    status: GameStatus = GameStatus.OPEN
    reminded_10m: bool = False
    reminded_start: bool = False
    created_at: datetime
    updated_at: datetime

    @property
    def is_open(self) -> bool:
        return self.status == GameStatus.OPEN
