"""Тесты прав администратора (ADMIN_USER_ID, владелец, Administrator, ADMIN_ROLE_ID)."""

from __future__ import annotations

from types import SimpleNamespace

from config import Settings
from utils.permissions import is_admin


def _settings(*, admin_user_id: int | None = None, admin_role_id: int | None = None) -> Settings:
    return Settings(admin_user_id=admin_user_id, admin_role_id=admin_role_id)


def _interaction(
    *,
    user_id: int,
    owner_id: int = 100,
    administrator: bool = False,
    roles: tuple[int, ...] = (),
    guild: bool = True,
):
    role_objects = tuple(SimpleNamespace(id=role_id) for role_id in roles)
    user = SimpleNamespace(
        id=user_id,
        guild_permissions=SimpleNamespace(administrator=administrator),
        roles=role_objects,
    )
    return SimpleNamespace(
        user=user,
        guild=SimpleNamespace(id=1, owner_id=owner_id) if guild else None,
    )


def test_admin_user_id_has_privileges_even_in_dm() -> None:
    settings = _settings(admin_user_id=958654235191443516)
    interaction = _interaction(user_id=958654235191443516, guild=False)
    assert is_admin(interaction, settings) is True


def test_admin_user_id_does_not_grant_to_others() -> None:
    settings = _settings(admin_user_id=1)
    assert is_admin(_interaction(user_id=2), settings) is False


def test_guild_owner_and_administrator_are_admins() -> None:
    settings = _settings()
    assert is_admin(_interaction(user_id=100, owner_id=100), settings) is True
    assert is_admin(_interaction(user_id=2, administrator=True), settings) is True
    assert is_admin(_interaction(user_id=2), settings) is False


def test_admin_role_is_checked_when_configured() -> None:
    settings = _settings(admin_role_id=777)
    assert is_admin(_interaction(user_id=2, roles=(10, 777)), settings) is True
    assert is_admin(_interaction(user_id=2, roles=(10,)), settings) is False
    # Без настроенной роли совпадение ID роли не даёт прав.
    assert is_admin(_interaction(user_id=2, roles=(777,)), _settings()) is False


def test_dm_non_admin_and_missing_guild() -> None:
    settings = _settings(admin_role_id=777, admin_user_id=1)
    assert is_admin(_interaction(user_id=2, guild=False), settings) is False


def test_user_without_optional_attributes_is_not_admin() -> None:
    interaction = SimpleNamespace(user=SimpleNamespace(id=5), guild=SimpleNamespace(owner_id=9))
    assert is_admin(interaction, _settings()) is False
