"""Репозиторий кэша ответов внешних API (SQLite + TTL)."""

from __future__ import annotations

import time
from datetime import datetime, timezone

from db.database import Database


class CacheRepository:
    """Хранит строковые значения с TTL в таблице `cache`."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _now_ts(now: datetime | None) -> float:
        if now is None:
            return time.time()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now.timestamp()

    async def get(self, key: str, *, now: datetime | None = None) -> str | None:
        """Возвращает значение, если срок не истёк; просроченное удаляет."""
        now_ts = self._now_ts(now)
        row = await self._db.fetchone(
            "SELECT value, expires_at FROM cache WHERE cache_key = ?", (key,)
        )
        if row is None:
            return None
        if float(row["expires_at"]) <= now_ts:
            await self.delete(key)
            return None
        return str(row["value"])

    async def set(
        self,
        key: str,
        value: str,
        ttl_seconds: int,
        *,
        now: datetime | None = None,
    ) -> None:
        """Сохраняет значение с TTL (в секундах)."""
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds должен быть положительным")
        now_dt = now or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        expires_at = now_dt.timestamp() + ttl_seconds
        await self._db.execute(
            """
            INSERT INTO cache (cache_key, value, expires_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (cache_key) DO UPDATE SET
                value = excluded.value,
                expires_at = excluded.expires_at,
                updated_at = excluded.updated_at
            """,
            (key, value, expires_at, now_dt.isoformat()),
        )

    async def delete(self, key: str) -> bool:
        rowcount = await self._db.execute_rowcount(
            "DELETE FROM cache WHERE cache_key = ?", (key,)
        )
        return rowcount > 0

    async def clear_expired(self, *, now: datetime | None = None) -> int:
        now_ts = self._now_ts(now)
        return await self._db.execute_rowcount(
            "DELETE FROM cache WHERE expires_at <= ?", (now_ts,)
        )
