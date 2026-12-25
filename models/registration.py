"""Модель привязки Discord-пользователя к Steam-аккаунту."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Registration(BaseModel):
    """Привязка Steam ↔ Discord в рамках сервера (guild)."""

    model_config = ConfigDict(from_attributes=True)

    guild_id: int
    discord_user_id: int
    steam_account_id: int
    persona_name: str
    steam_id64: str | None = None
    created_at: datetime
    updated_at: datetime
