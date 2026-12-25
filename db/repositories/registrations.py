"""Репозиторий привязок Steam ↔ Discord."""

from __future__ import annotations

from datetime import datetime

import aiosqlite

from db.database import Database
from db.repositories._helpers import parse_iso, to_iso, utc_now
from models.registration import Registration


class RegistrationRepository:
    """CRUD для таблицы `registrations` (в рамках guild)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _row_to_model(row: aiosqlite.Row) -> Registration:
        created = parse_iso(row["created_at"])
        updated = parse_iso(row["updated_at"])
        assert created is not None and updated is not None
        return Registration(
            guild_id=row["guild_id"],
            discord_user_id=row["discord_user_id"],
            steam_account_id=row["steam_account_id"],
            persona_name=row["persona_name"],
            steam_id64=row["steam_id64"],
            created_at=created,
            updated_at=updated,
        )

    async def get_by_discord(self, guild_id: int, discord_user_id: int) -> Registration | None:
        row = await self._db.fetchone(
            "SELECT * FROM registrations WHERE guild_id = ? AND discord_user_id = ?",
            (guild_id, discord_user_id),
        )
        return self._row_to_model(row) if row else None

    async def get_by_steam(self, guild_id: int, steam_account_id: int) -> Registration | None:
        row = await self._db.fetchone(
            "SELECT * FROM registrations WHERE guild_id = ? AND steam_account_id = ?",
            (guild_id, steam_account_id),
        )
        return self._row_to_model(row) if row else None

    async def upsert(
        self,
        guild_id: int,
        discord_user_id: int,
        steam_account_id: int,
        persona_name: str,
        steam_id64: str | None = None,
        *,
        now: datetime | None = None,
    ) -> Registration:
        """Создаёт или обновляет привязку пользователя.

        Может поднять `aiosqlite.IntegrityError`, если Steam уже привязан к
        другому пользователю в этом же guild (UNIQUE(guild_id, steam_account_id)).
        """
        timestamp = to_iso(now or utc_now())
        await self._db.execute(
            """
            INSERT INTO registrations (
                guild_id, discord_user_id, steam_account_id, persona_name,
                steam_id64, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (guild_id, discord_user_id) DO UPDATE SET
                steam_account_id = excluded.steam_account_id,
                persona_name = excluded.persona_name,
                steam_id64 = excluded.steam_id64,
                updated_at = excluded.updated_at
            """,
            (
                guild_id,
                discord_user_id,
                steam_account_id,
                persona_name,
                steam_id64,
                timestamp,
                timestamp,
            ),
        )
        registration = await self.get_by_discord(guild_id, discord_user_id)
        if registration is None:  # pragma: no cover - защита от неожиданного состояния БД
            raise RuntimeError("Не удалось сохранить регистрацию")
        return registration

    async def delete(self, guild_id: int, discord_user_id: int) -> bool:
        rowcount = await self._db.execute_rowcount(
            "DELETE FROM registrations WHERE guild_id = ? AND discord_user_id = ?",
            (guild_id, discord_user_id),
        )
        return rowcount > 0
