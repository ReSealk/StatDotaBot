"""Репозиторий подписок и активных таймеров рун."""

from __future__ import annotations

from datetime import datetime

import aiosqlite

from db.database import Database
from db.repositories._helpers import parse_iso, to_iso, utc_now
from models.timers import TimerChannel


class TimerRepository:
    """Таблица `timer_channels`: подписка канала и состояние таймера."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _row_to_model(row: aiosqlite.Row) -> TimerChannel:
        created = parse_iso(row["created_at"])
        updated = parse_iso(row["updated_at"])
        assert created is not None and updated is not None
        return TimerChannel(
            channel_id=row["channel_id"],
            guild_id=row["guild_id"],
            subscribed_by=row["subscribed_by"],
            active=bool(row["active"]),
            started_by=row["started_by"],
            started_at=parse_iso(row["started_at"]),
            next_reminder_at=parse_iso(row["next_reminder_at"]),
            created_at=created,
            updated_at=updated,
        )

    async def subscribe(
        self,
        *,
        channel_id: int,
        guild_id: int,
        user_id: int,
        now: datetime | None = None,
    ) -> TimerChannel:
        """Подписывает канал, не меняя состояние уже активного таймера."""
        timestamp = to_iso(now or utc_now())
        await self._db.execute(
            """
            INSERT INTO timer_channels (
                channel_id, guild_id, subscribed_by, active, started_by,
                started_at, next_reminder_at, created_at, updated_at
            )
            VALUES (?, ?, ?, 0, NULL, NULL, NULL, ?, ?)
            ON CONFLICT (channel_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                subscribed_by = excluded.subscribed_by,
                updated_at = excluded.updated_at
            """,
            (channel_id, guild_id, user_id, timestamp, timestamp),
        )
        channel = await self.get(channel_id)
        if channel is None:  # pragma: no cover
            raise RuntimeError("Не удалось сохранить подписку на таймер")
        return channel

    async def start(
        self,
        *,
        channel_id: int,
        guild_id: int,
        user_id: int,
        started_at: datetime,
        next_reminder_at: datetime,
        now: datetime | None = None,
    ) -> TimerChannel:
        """Запускает (или перезапускает) таймер и подписку канала."""
        timestamp = to_iso(now or utc_now())
        await self._db.execute(
            """
            INSERT INTO timer_channels (
                channel_id, guild_id, subscribed_by, active, started_by,
                started_at, next_reminder_at, created_at, updated_at
            )
            VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
            ON CONFLICT (channel_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                subscribed_by = excluded.subscribed_by,
                active = 1,
                started_by = excluded.started_by,
                started_at = excluded.started_at,
                next_reminder_at = excluded.next_reminder_at,
                updated_at = excluded.updated_at
            """,
            (
                channel_id,
                guild_id,
                user_id,
                user_id,
                to_iso(started_at),
                to_iso(next_reminder_at),
                timestamp,
                timestamp,
            ),
        )
        channel = await self.get(channel_id)
        if channel is None:  # pragma: no cover
            raise RuntimeError("Не удалось запустить таймер")
        return channel

    async def stop(self, channel_id: int, *, now: datetime | None = None) -> bool:
        """Останавливает активный таймер канала; False если он не был активен."""
        rowcount = await self._db.execute_rowcount(
            """
            UPDATE timer_channels
            SET active = 0, next_reminder_at = NULL, updated_at = ?
            WHERE channel_id = ? AND active = 1
            """,
            (to_iso(now or utc_now()), channel_id),
        )
        return rowcount > 0

    async def get(self, channel_id: int) -> TimerChannel | None:
        row = await self._db.fetchone(
            "SELECT * FROM timer_channels WHERE channel_id = ?", (channel_id,)
        )
        return self._row_to_model(row) if row else None

    async def list_active(self) -> list[TimerChannel]:
        rows = await self._db.fetchall(
            "SELECT * FROM timer_channels WHERE active = 1 ORDER BY next_reminder_at ASC"
        )
        return [self._row_to_model(row) for row in rows]

    async def set_next_reminder(
        self,
        channel_id: int,
        next_reminder_at: datetime,
        *,
        now: datetime | None = None,
    ) -> bool:
        rowcount = await self._db.execute_rowcount(
            """
            UPDATE timer_channels
            SET next_reminder_at = ?, updated_at = ?
            WHERE channel_id = ? AND active = 1
            """,
            (to_iso(next_reminder_at), to_iso(now or utc_now()), channel_id),
        )
        return rowcount > 0
