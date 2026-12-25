"""Исключения приложения."""

from __future__ import annotations


class DotaBotError(Exception):
    """Базовое исключение DotaBot."""


class UserError(DotaBotError):
    """Ошибка, которую безопасно показать пользователю как есть."""


class HeroResolutionError(UserError):
    """Не удалось однозначно определить героя по названию."""


class ExternalAPIError(DotaBotError):
    """Ошибка внешнего HTTP API."""

    def __init__(
        self,
        service: str,
        message: str,
        *,
        status: int | None = None,
        user_message: str | None = None,
    ) -> None:
        super().__init__(f"{service}: {message}")
        self.service = service
        self.message = message
        self.status = status
        self.user_message = user_message


class NotFoundError(ExternalAPIError):
    """Ресурс не найден (HTTP 404)."""


class RateLimitExceeded(DotaBotError):
    """Исчерпан локальный лимит запросов или API вернул 429."""

    def __init__(self, service: str, retry_after: float, message: str | None = None) -> None:
        self.service = service
        self.retry_after = max(0.0, float(retry_after))
        super().__init__(message or f"{service}: rate limit exceeded, retry after {retry_after}s")
