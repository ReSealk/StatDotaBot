"""HTTP-клиент на aiohttp с rate-limit, таймаутами и retry/backoff."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import aiohttp

from config import (
    DEFAULT_BACKOFF_BASE_SECONDS,
    DEFAULT_BACKOFF_MAX_SECONDS,
    DEFAULT_HTTP_MAX_ATTEMPTS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    MAX_RETRY_WAIT_SECONDS,
    RETRYABLE_HTTP_STATUSES,
    RETRY_AFTER_DEFAULT_SECONDS,
    USER_AGENT,
)
from services.rate_limiter import RateLimiter
from utils.errors import ExternalAPIError, NotFoundError, RateLimitExceeded

logger = logging.getLogger(__name__)

Sleeper = Callable[[float], Awaitable[None]]
RandomFn = Callable[[], float]


class HttpClient:
    """Небольшой JSON-клиент для внешних API.

    - Все запросы проходят через `RateLimiter.acquire()`.
    - 429, 5xx, сетевые ошибки и таймауты повторяются с экспоненциальной
      задержкой и джиттером.
    - 404 и прочие 4xx не повторяются.
    - Токены и API-ключи не попадают в логи: логируется только путь без query.
    """

    def __init__(
        self,
        *,
        base_url: str,
        service_name: str,
        limiter: RateLimiter,
        timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        max_attempts: int = DEFAULT_HTTP_MAX_ATTEMPTS,
        backoff_base: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_max: float = DEFAULT_BACKOFF_MAX_SECONDS,
        default_headers: Mapping[str, str] | None = None,
        session: aiohttp.ClientSession | None = None,
        sleeper: Sleeper | None = None,
        random_fn: RandomFn = random.random,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.service_name = service_name
        self.limiter = limiter
        self.timeout = float(timeout)
        self.max_attempts = max(1, int(max_attempts))
        self.backoff_base = float(backoff_base)
        self.backoff_max = float(backoff_max)
        self.default_headers = {"User-Agent": USER_AGENT, **dict(default_headers or {})}
        self._session = session
        self._owns_session = session is None
        self._sleeper: Sleeper = sleeper or asyncio.sleep
        self._random = random_fn

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            if not self._owns_session:
                raise RuntimeError("Внешняя aiohttp-сессия закрыта")
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout)
            )
        return self._session

    async def close(self) -> None:
        """Закрывает сессию, только если клиент создал её сам."""
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def get_json(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        return await self.request_json("GET", path, params=params, headers=headers)

    async def post_json(
        self,
        path: str,
        *,
        json_body: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        return await self.request_json("POST", path, json_body=json_body, headers=headers)

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        """Выполняет JSON-запрос с retry и возвращает разобранный ответ."""
        url = path if path.startswith(("http://", "https://")) else f"{self.base_url}/{path.lstrip('/')}"
        safe_url = url.split("?", 1)[0]
        merged_headers = {**self.default_headers, **dict(headers or {})}
        last_error: ExternalAPIError | None = None

        for attempt in range(1, self.max_attempts + 1):
            await self.limiter.acquire()
            try:
                timeout = aiohttp.ClientTimeout(total=self.timeout)
                async with self.session.request(
                    method,
                    url,
                    params=dict(params) if params else None,
                    json=dict(json_body) if json_body is not None else None,
                    headers=merged_headers,
                    timeout=timeout,
                ) as response:
                    self.limiter.observe_headers(response.headers)
                    status = response.status

                    if 200 <= status < 300:
                        if status == 204:
                            return None
                        try:
                            return await response.json(content_type=None)
                        except (ValueError, aiohttp.ContentTypeError) as exc:
                            raise ExternalAPIError(
                                self.service_name,
                                f"Некорректный JSON от {safe_url} (HTTP {status})",
                                status=status,
                            ) from exc

                    if status == 404:
                        raise NotFoundError(
                            self.service_name,
                            f"Ресурс не найден: {safe_url}",
                            status=status,
                        )

                    if status == 429:
                        retry_after = self._parse_retry_after(response.headers)
                        self.limiter.penalize(retry_after)
                        if retry_after > MAX_RETRY_WAIT_SECONDS:
                            raise RateLimitExceeded(self.service_name, retry_after)
                        last_error = ExternalAPIError(
                            self.service_name,
                            f"HTTP 429 от {safe_url}",
                            status=status,
                        )
                        if attempt >= self.max_attempts:
                            raise RateLimitExceeded(
                                self.service_name, max(retry_after, 1.0)
                            ) from last_error
                        logger.warning(
                            "%s: HTTP 429 (%s), повтор через %.1f с (попытка %d/%d)",
                            self.service_name,
                            safe_url,
                            retry_after,
                            attempt,
                            self.max_attempts,
                        )
                        if retry_after <= 0:
                            await self._sleeper(self._backoff_delay(attempt))
                        continue

                    if status in RETRYABLE_HTTP_STATUSES or status >= 500:
                        last_error = ExternalAPIError(
                            self.service_name,
                            f"HTTP {status} от {safe_url}",
                            status=status,
                        )
                    else:
                        message = await self._extract_error_message(response)
                        raise ExternalAPIError(
                            self.service_name,
                            f"HTTP {status} от {safe_url}: {message}",
                            status=status,
                        )

            except (NotFoundError, RateLimitExceeded):
                raise
            except ExternalAPIError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError) as exc:
                last_error = ExternalAPIError(
                    self.service_name,
                    f"Сетевая ошибка при запросе {safe_url}: {type(exc).__name__}",
                )

            if attempt >= self.max_attempts:
                break
            delay = self._backoff_delay(attempt)
            logger.warning(
                "%s: %s; повтор через %.2f с (попытка %d/%d)",
                self.service_name,
                last_error.message if last_error else "неизвестная ошибка",
                delay,
                attempt,
                self.max_attempts,
            )
            await self._sleeper(delay)

        if last_error is not None:
            raise last_error
        raise ExternalAPIError(self.service_name, f"Не удалось выполнить запрос {safe_url}")

    def _backoff_delay(self, attempt: int) -> float:
        base = min(self.backoff_max, self.backoff_base * (2 ** (attempt - 1)))
        jitter = 0.75 + 0.5 * self._random()
        return min(self.backoff_max, base * jitter)

    @staticmethod
    def _parse_retry_after(headers: Mapping[str, str]) -> float:
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw:
            try:
                return max(0.0, float(raw.strip()))
            except ValueError:
                try:
                    when = parsedate_to_datetime(raw)
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
                except (TypeError, ValueError):
                    pass
        return RETRY_AFTER_DEFAULT_SECONDS

    @staticmethod
    async def _extract_error_message(response: aiohttp.ClientResponse) -> str:
        try:
            body = await response.text()
        except Exception:  # pragma: no cover - диагностическое сообщение
            return "без описания"
        compact = " ".join(body.split())
        return compact[:200] if compact else "без описания"
