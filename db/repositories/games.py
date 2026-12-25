"""Репозиторий сборов на игру и их участников."""

from __future__ import annotations

from datetime import datetime

import aiosqlite

from config import GAME_TITLE
from db.database import Database
from db.repositories._helpers import parse_iso, to_iso, utc_now
from models.game import Game, GameStatus


class GameRepository:
    """Хранит сборы, участников и флаги напоминаний."""

    _REMINDER_COLUMNS = {"10m": "reminded_10m", "start": "reminded_start"}

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _row_to_model(row: aiosqlite.Row) -> Game:
        created = parse_iso(row["created_at"])
        updated = parse_iso(row["updated_at"])
        assert created is not None and updated is not None
        return Game(
            id=row["id"],
            guild_id=row["guild_id"],
            channel_id=row["channel_id"],
            message_id=row["message_id"],
            host_id=row["host_id"],
            title=row["title"],
            scheduled_at=parse_iso(row["scheduled_at"]),
            min_players=row["min_players"],
            status=GameStatus(row["status"]),
            reminded_10m=bool(row["reminded_10m"]),
            reminded_start=bool(row["reminded_start"]),
            created_at=created,
            updated_at=updated,
        )

    async def create(
        self,
        *,
        guild_id: int,
        channel_id: int,
        host_id: int,
        min_players: int,
        scheduled_at: datetime | None = None,
        title: str = GAME_TITLE,
        now: datetime | None = None,
    ) -> Game:
        """Создаёт новый открытый сбор."""
        timestamp = to_iso(now or utc_now())
        game_id = await self._db.execute(
            """
            INSERT INTO games (
                guild_id, channel_id, message_id, host_id, title, scheduled_at,
                min_players, status, reminded_10m, reminded_start, created_at, updated_at
            )
            VALUES (?, ?, NULL, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                guild_id,
                channel_id,
                host_id,
                title,
                to_iso(scheduled_at) if scheduled_at else None,
                min_players,
                GameStatus.OPEN.value,
                timestamp,
                timestamp,
            ),
        )
        game = await self.get(game_id)
        if game is None:  # pragma: no cover
            raise RuntimeError("Не удалось создать сбор")
        return game

    async def get(self, game_id: int) -> Game | None:
        row = await self._db.fetchone("SELECT * FROM games WHERE id = ?", (game_id,))
        return self._row_to_model(row) if row else None

    async def get_open_for_channel(self, guild_id: int, channel_id: int) -> Game | None:
        row = await self._db.fetchone(
            """
            SELECT * FROM games
            WHERE guild_id = ? AND channel_id = ? AND status = ?
            ORDER BY id DESC LIMIT 1
            """,
            (guild_id, channel_id, GameStatus.OPEN.value),
        )
        return self._row_to_model(row) if row else None

    async def list_open(self) -> list[Game]:
        rows = await self._db.fetchall(
            "SELECT * FROM games WHERE status = ? ORDER BY id ASC",
            (GameStatus.OPEN.value,),
        )
        return [self._row_to_model(row) for row in rows]

    async def set_message_id(self, game_id: int, message_id: int) -> None:
        await self._db.execute(
            "UPDATE games SET message_id = ?, updated_at = ? WHERE id = ?",
            (message_id, to_iso(utc_now()), game_id),
        )

    async def set_scheduled_at(
        self,
        game_id: int,
        scheduled_at: datetime | None,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Меняет время сбора и сбрасывает отправленные напоминания."""
        timestamp = to_iso(now or utc_now())
        rowcount = await self._db.execute_rowcount(
            """
            UPDATE games
            SET scheduled_at = ?, reminded_10m = 0, reminded_start = 0, updated_at = ?
            WHERE id = ? AND status = ?
            """,
            (
                to_iso(scheduled_at) if scheduled_at else None,
                timestamp,
                game_id,
                GameStatus.OPEN.value,
            ),
        )
        return rowcount > 0

    async def set_min_players(
        self,
        game_id: int,
        min_players: int,
        *,
        now: datetime | None = None,
    ) -> bool:
        rowcount = await self._db.execute_rowcount(
            """
            UPDATE games SET min_players = ?, updated_at = ?
            WHERE id = ? AND status = ?
            """,
            (min_players, to_iso(now or utc_now()), game_id, GameStatus.OPEN.value),
        )
        return rowcount > 0

    async def transition_status(
        self,
        game_id: int,
        new_status: GameStatus,
        *,
        expected: GameStatus = GameStatus.OPEN,
        now: datetime | None = None,
    ) -> bool:
        """Атомарно меняет статус, только если текущий равен `expected`."""
        rowcount = await self._db.execute_rowcount(
            "UPDATE games SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
            (new_status.value, to_iso(now or utc_now()), game_id, expected.value),
        )
        return rowcount > 0

    async def add_participant(
        self,
        game_id: int,
        user_id: int,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Добавляет участника в открытый сбор; False если уже записан/закрыт."""
        rowcount = await self._db.execute_rowcount(
            """
            INSERT OR IGNORE INTO game_participants (game_id, user_id, joined_at)
            SELECT ?, ?, ?
            WHERE EXISTS (SELECT 1 FROM games WHERE id = ? AND status = ?)
            """,
            (
                game_id,
                user_id,
                to_iso(now or utc_now()),
                game_id,
                GameStatus.OPEN.value,
            ),
        )
        return rowcount > 0

    async def remove_participant(self, game_id: int, user_id: int) -> bool:
        """Удаляет участника из открытого сбора; False если его не было/закрыт."""
        rowcount = await self._db.execute_rowcount(
            """
            DELETE FROM game_participants
            WHERE game_id = ? AND user_id = ?
              AND EXISTS (SELECT 1 FROM games WHERE id = ? AND status = ?)
            """,
            (game_id, user_id, game_id, GameStatus.OPEN.value),
        )
        return rowcount > 0

    async def list_participant_ids(self, game_id: int) -> list[int]:
        rows = await self._db.fetchall(
            "SELECT user_id FROM game_participants WHERE game_id = ? ORDER BY joined_at, user_id",
            (game_id,),
        )
        return [int(row["user_id"]) for row in rows]

    async def count_participants(self, game_id: int) -> int:
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS cnt FROM game_participants WHERE game_id = ?", (game_id,)
        )
        return int(row["cnt"]) if row else 0

    async def mark_reminder(
        self,
        game_id: int,
        kind: str,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Атомарно помечает напоминание отправленным.

        `kind`: `"10m"` (раннее напоминание) или `"start"` (момент старта).
        Возвращает True, только если флаг был установлен впервые.
        Для `"start"` также выставляется флаг `reminded_10m`, чтобы раннее
        напоминание не пришло после старта.
        """
        if kind not in self._REMINDER_COLUMNS:
            raise ValueError(f"Неизвестный тип напоминания: {kind!r}")
        timestamp = to_iso(now or utc_now())
        if kind == "start":
            rowcount = await self._db.execute_rowcount(
                """
                UPDATE games
                SET reminded_start = 1, reminded_10m = 1, updated_at = ?
                WHERE id = ? AND status = ? AND reminded_start = 0
                """,
                (timestamp, game_id, GameStatus.OPEN.value),
            )
        else:
            rowcount = await self._db.execute_rowcount(
                """
                UPDATE games
                SET reminded_10m = 1, updated_at = ?
                WHERE id = ? AND status = ? AND reminded_10m = 0 AND reminded_start = 0
                """,
                (timestamp, game_id, GameStatus.OPEN.value),
            )
        return rowcount > 0

    async def delete(self, game_id: int) -> bool:
        rowcount = await self._db.execute_rowcount("DELETE FROM games WHERE id = ?", (game_id,))
        return rowcount > 0
