"""Проверка прав администратора для команд и кнопок."""

from __future__ import annotations

import discord

from config import Settings


def is_admin(interaction: discord.Interaction, settings: Settings) -> bool:
    """Является ли автор interaction администратором.

    Администратором считается:
    - пользователь с ID из `ADMIN_USER_ID` (работает и в ЛС);
    - владелец сервера или участник с правом `Administrator`;
    - участник с ролью `ADMIN_ROLE_ID`, если она задана.
    """
    user = interaction.user
    user_id = getattr(user, "id", None)
    if settings.admin_user_id is not None and user_id == settings.admin_user_id:
        return True

    guild = interaction.guild
    if guild is None:
        return False
    if getattr(guild, "owner_id", None) == user_id:
        return True

    guild_permissions = getattr(user, "guild_permissions", None)
    if getattr(guild_permissions, "administrator", False):
        return True

    role_id = settings.admin_role_id
    if role_id is None:
        return False
    return any(getattr(role, "id", None) == role_id for role in getattr(user, "roles", ()))


__all__ = ["is_admin"]
