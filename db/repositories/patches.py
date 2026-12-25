"""Репозиторий состояния патчей."""

from __future__ import annotations

import aiosqlite

from config import PATCH_SOURCE_STEAM_NEWS
from db.database import Database
from db.repositories._helpers import parse_iso, to_iso
from models.patches import PatchState


class PatchRepository:
    """Хранит последний обработанный патч для каждого источника."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _row_to_model(row: aiosqlite.Row) -> PatchState:
        published = parse_iso(row["published_at"])
        updated = parse_iso(row["updated_at"])
        assert published is not None and updated is not None
        return PatchState(
            source=row["source"],
            external_id=row["external_id"],
            version=row["version"],
            title=row["title"],
            url=row["url"],
            published_at=published,
            content_hash=row["content_hash"],
            summary=row["summary"],
            raw_content=row["raw_content"] or "",
            datafeed_json=row["datafeed_json"],
            updated_at=updated,
        )

    async def get_state(self, source: str = PATCH_SOURCE_STEAM_NEWS) -> PatchState | None:
        row = await self._db.fetchone("SELECT * FROM patch_state WHERE source = ?", (source,))
        return self._row_to_model(row) if row else None

    async def save_state(self, state: PatchState) -> None:
        await self._db.execute(
            """
            INSERT INTO patch_state (
                source, external_id, version, title, url, published_at,
                content_hash, summary, raw_content, datafeed_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (source) DO UPDATE SET
                external_id = excluded.external_id,
                version = excluded.version,
                title = excluded.title,
                url = excluded.url,
                published_at = excluded.published_at,
                content_hash = excluded.content_hash,
                summary = excluded.summary,
                raw_content = excluded.raw_content,
                datafeed_json = excluded.datafeed_json,
                updated_at = excluded.updated_at
            """,
            (
                state.source,
                state.external_id,
                state.version,
                state.title,
                state.url,
                to_iso(state.published_at),
                state.content_hash,
                state.summary,
                state.raw_content,
                state.datafeed_json,
                to_iso(state.updated_at),
            ),
        )
