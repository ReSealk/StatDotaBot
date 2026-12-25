"""Общие фикстуры тестов."""

from __future__ import annotations

from types import SimpleNamespace

import pytest_asyncio

from db.database import Database
from db.repositories import (
    CacheRepository,
    GameRepository,
    PatchRepository,
    RegistrationRepository,
    TimerRepository,
)


@pytest_asyncio.fixture
async def db(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    await database.connect()
    yield database
    await database.close()


@pytest_asyncio.fixture
async def repos(db):
    return SimpleNamespace(
        registrations=RegistrationRepository(db),
        games=GameRepository(db),
        cache=CacheRepository(db),
        patches=PatchRepository(db),
        timers=TimerRepository(db),
    )
