"""In-memory каталог героев поверх кэша OpenDota."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from config import CACHE_TTL_HEROES
from models.opendota import Hero
from services.opendota import OpenDotaService
from utils.errors import ExternalAPIError, HeroResolutionError
from utils.heroes import resolve_hero, resolve_hero_list


class HeroCatalog:
    """Кэширует список героев в памяти и умеет искать по имени/алиасу/ID."""

    def __init__(
        self,
        opendota: OpenDotaService,
        *,
        ttl_seconds: int = CACHE_TTL_HEROES,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._opendota = opendota
        self._ttl = ttl_seconds
        self._monotonic = monotonic
        self._heroes: list[Hero] = []
        self._by_id: dict[int, Hero] = {}
        self._fetched_at: float | None = None
        self._lock = asyncio.Lock()

    async def _ensure_loaded(self) -> list[Hero]:
        now = self._monotonic()
        if self._heroes and self._fetched_at is not None and now - self._fetched_at < self._ttl:
            return self._heroes
        async with self._lock:
            now = self._monotonic()
            if self._heroes and self._fetched_at is not None and now - self._fetched_at < self._ttl:
                return self._heroes
            try:
                heroes = await self._opendota.get_heroes()
            except ExternalAPIError:
                if self._heroes:
                    return self._heroes
                raise
            self._heroes = list(heroes)
            self._by_id = {hero.id: hero for hero in heroes}
            self._fetched_at = self._monotonic()
            return self._heroes

    async def all(self) -> list[Hero]:
        """Список всех героев (обновляется раз в сутки)."""
        return list(await self._ensure_loaded())

    async def by_id(self) -> dict[int, Hero]:
        """Словарь `hero_id -> Hero`."""
        await self._ensure_loaded()
        return dict(self._by_id)

    async def resolve(self, query: str) -> Hero:
        """Находит героя по названию или алиасу."""
        heroes = await self._ensure_loaded()
        return resolve_hero(query, heroes)

    async def resolve_many(self, raw: str, *, max_picks: int | None = None) -> list[Hero]:
        """Разбирает список героев из строки."""
        heroes = await self._ensure_loaded()
        return resolve_hero_list(raw, heroes, max_picks=max_picks)

    async def display_name(self, hero_id: int) -> str:
        """Имя героя по ID; для неизвестного ID — `Герой #id`."""
        await self._ensure_loaded()
        hero = self._by_id.get(hero_id)
        return hero.localized_name if hero else f"Герой #{hero_id}"

    @staticmethod
    def unknown_name(hero_id: int) -> str:
        return f"Герой #{hero_id}"


__all__ = ["HeroCatalog", "HeroResolutionError"]
