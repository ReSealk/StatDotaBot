"""Базовые Embed-хелперы и форматирование ответов."""

from __future__ import annotations

import discord

from config import (
    EMBED_COLOR_DOTA,
    EMBED_COLOR_ERROR,
    EMBED_COLOR_INFO,
    EMBED_COLOR_SUCCESS,
    EMBED_COLOR_WARNING,
    EMBED_DESCRIPTION_LIMIT,
)
from utils.text import truncate


def error_embed(message: str, *, title: str = "Ошибка") -> discord.Embed:
    """Стандартный Embed ошибки."""
    embed = discord.Embed(
        title=f"❌ {title}",
        description=truncate(message, EMBED_DESCRIPTION_LIMIT),
        color=EMBED_COLOR_ERROR,
    )
    return embed


def info_embed(title: str, description: str = "", *, color: int = EMBED_COLOR_INFO) -> discord.Embed:
    """Информационный Embed."""
    embed = discord.Embed(
        title=title,
        description=truncate(description, EMBED_DESCRIPTION_LIMIT) if description else None,
        color=color,
    )
    return embed


def success_embed(title: str, description: str = "") -> discord.Embed:
    return info_embed(title, description, color=EMBED_COLOR_SUCCESS)


def warning_embed(title: str, description: str = "") -> discord.Embed:
    return info_embed(title, description, color=EMBED_COLOR_WARNING)


def dota_embed(title: str, description: str = "") -> discord.Embed:
    return info_embed(title, description, color=EMBED_COLOR_DOTA)
