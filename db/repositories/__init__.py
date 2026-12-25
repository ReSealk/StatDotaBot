"""Репозитории БД."""

from db.repositories.cache import CacheRepository
from db.repositories.games import GameRepository
from db.repositories.patches import PatchRepository
from db.repositories.registrations import RegistrationRepository
from db.repositories.timers import TimerRepository

__all__ = [
    "CacheRepository",
    "GameRepository",
    "PatchRepository",
    "RegistrationRepository",
    "TimerRepository",
]
