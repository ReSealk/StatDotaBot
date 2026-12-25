"""Асинхронная обёртка над SQLite (aiosqlite)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Iterable

import aiosqlite

from db.schema import SCHEMA_SQL

logger = logging.getLogger(__name__)


class Database:
    """Одно соединение SQLite с WAL, внешними ключами и блокировкой записей.

    SQLite-соединение используется совместно всеми репозиториями. Запись
    сериализуется `asyncio.Lock`, чтение безопасно на уровне aiosqlite.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._conn is not None

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не подключена: вызовите Database.connect()")
        return self._conn

    async def connect(self) -> None:
        """Открывает соединение, создаёт каталог и применяет схему."""
        if self._conn is not None:
            return
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON")
        await self._conn.execute("PRAGMA journal_mode = WAL")
        await self._conn.execute("PRAGMA synchronous = NORMAL")
        await self._conn.execute("PRAGMA busy_timeout = 5000")
        await self._conn.executescript(SCHEMA_SQL)
        await self._conn.commit()
        logger.info("SQLite подключена: %s", self.path)

    async def close(self) -> None:
        """Закрывает соединение."""
        if self._conn is None:
            return
        await self._conn.close()
        self._conn = None
        logger.info("SQLite закрыта")

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Выполняет запрос с коммитом; возвращает `lastrowid`."""
        async with self._write_lock:
            cursor = await self.connection.execute(sql, tuple(params))
            await self.connection.commit()
            lastrowid = cursor.lastrowid or 0
            await cursor.close()
            return int(lastrowid)

    async def execute_rowcount(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Выполняет запрос с коммитом; возвращает число затронутых строк."""
        async with self._write_lock:
            cursor = await self.connection.execute(sql, tuple(params))
            await self.connection.commit()
            rowcount = cursor.rowcount if cursor.rowcount is not None else 0
            await cursor.close()
            return int(rowcount)

    async def fetchone(self, sql: str, params: Iterable[Any] = ()) -> aiosqlite.Row | None:
        """Возвращает одну строку или None."""
        cursor = await self.connection.execute(sql, tuple(params))
        row = await cursor.fetchone()
        await cursor.close()
        return row

    async def fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[aiosqlite.Row]:
        """Возвращает все строки."""
        cursor = await self.connection.execute(sql, tuple(params))
        rows = await cursor.fetchall()
        await cursor.close()
        return list(rows)
