"""Централизованный rate-limiter с очередью и поддержкой X-Rate-Limit-*.

Каждый внешний сервис получает собственный экземпляр `RateLimiter`. Запросы
проходят через `acquire()`: локальное окно на минуту и суточный счётчик
сериализуются `asyncio.Lock`, поэтому при исчерпании лимита запросы ждут в
очереди, а не отправляются все одновременно.

Заголовки OpenDota `X-Rate-Limit-Remaining-Minute` и
`X-Rate-Limit-Remaining-Day` учитываются через `observe_headers()`: при нуле
оставшихся минут запросы ждут следующего минутного окна, при нуле оставшихся
запросов в сутки — выбрасывается `RateLimitExceeded` до смены UTC-суток.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta, timezone

from config import RATE_LIMIT_WINDOW_SECONDS
from utils.errors import RateLimitExceeded

logger = logging.getLogger(__name__)

Clock = Callable[[], float]
Sleeper = Callable[[float], Awaitable[None]]

_REMAINING_MINUTE_HEADER = "x-rate-limit-remaining-minute"
_REMAINING_DAY_HEADER = "x-rate-limit-remaining-day"
_ONE_DAY = timedelta(days=1)


class RateLimiter:
    """Очередь запросов с минутным окном, суточным лимитом и backpressure."""

    def __init__(
        self,
        name: str,
        *,
        requests_per_minute: int,
        requests_per_day: int,
        window_seconds: float = RATE_LIMIT_WINDOW_SECONDS,
        max_wait_seconds: float | None = None,
        clock: Clock = time.time,
        sleeper: Sleeper = asyncio.sleep,
    ) -> None:
        if requests_per_minute <= 0 or requests_per_day <= 0:
            raise ValueError("Лимиты запросов должны быть положительными")
        self.name = name
        self.requests_per_minute = requests_per_minute
        self.requests_per_day = requests_per_day
        self.window_seconds = float(window_seconds)
        self.max_wait_seconds = max_wait_seconds
        self._clock = clock
        self._sleeper = sleeper
        self._lock = asyncio.Lock()
        self._window: deque[float] = deque()
        self._daily_count = 0
        self._day_key = self._day_key_for(clock())
        self._minute_blocked_until = 0.0
        self._day_exhausted = False
        self._server_remaining_minute: int | None = None
        self._server_remaining_day: int | None = None
        self._total_requests = 0

    @property
    def total_requests(self) -> int:
        return self._total_requests

    @property
    def remaining_today(self) -> int:
        return max(0, self.requests_per_day - self._daily_count)

    @staticmethod
    def _day_key_for(timestamp: float) -> str:
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()

    @staticmethod
    def _seconds_until_utc_midnight(timestamp: float) -> float:
        now = datetime.fromtimestamp(timestamp, tz=timezone.utc)
        next_day = (now + _ONE_DAY).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(1.0, (next_day - now).total_seconds())

    def _roll_day(self, now: float) -> None:
        current_key = self._day_key_for(now)
        if current_key == self._day_key:
            return
        self._day_key = current_key
        self._daily_count = 0
        self._day_exhausted = False
        self._server_remaining_day = None
        self._server_remaining_minute = None
        self._minute_blocked_until = 0.0

    def _prune_window(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._window and self._window[0] <= cutoff:
            self._window.popleft()

    async def acquire(self) -> None:
        """Занимает слот запроса, при необходимости ожидая в очереди."""
        async with self._lock:
            while True:
                now = self._clock()
                self._roll_day(now)
                if self._day_exhausted or self._daily_count >= self.requests_per_day:
                    raise RateLimitExceeded(
                        self.name,
                        self._seconds_until_utc_midnight(now),
                        f"{self.name}: исчерпан суточный лимит запросов",
                    )

                self._prune_window(now)
                wait_until = 0.0
                if self._minute_blocked_until > now:
                    wait_until = max(wait_until, self._minute_blocked_until - now)
                if len(self._window) >= self.requests_per_minute:
                    wait_until = max(
                        wait_until,
                        self._window[0] + self.window_seconds - now + 0.001,
                    )
                if wait_until <= 0:
                    self._window.append(now)
                    self._daily_count += 1
                    self._total_requests += 1
                    if self._total_requests == 1 or self._total_requests % 25 == 0:
                        logger.info(
                            "RateLimiter[%s]: запрос #%d, осталось сегодня %d",
                            self.name,
                            self._total_requests,
                            self.remaining_today,
                        )
                    return
                if self.max_wait_seconds is not None and wait_until > self.max_wait_seconds:
                    raise RateLimitExceeded(
                        self.name,
                        wait_until,
                        f"{self.name}: лимит запросов временно исчерпан, "
                        f"повторите через {int(wait_until) + 1} с",
                    )
                logger.debug("RateLimiter[%s]: ожидание %.2f с", self.name, wait_until)
                await self._sleeper(wait_until)

    def observe_headers(self, headers: Mapping[str, str]) -> None:
        """Учитывает `X-Rate-Limit-Remaining-*` из ответа сервера.

        Метод синхронный и вызывается после каждого HTTP-ответа. Значения
        трактуются консервативно: если сервер сообщает, что запросов осталось
        меньше, чем считает локальный счётчик, локальный счётчик подтягивается
        к серверной оценке.
        """
        normalized = {str(key).lower(): str(value) for key, value in headers.items()}
        remaining_minute = self._parse_non_negative_int(
            normalized.get(_REMAINING_MINUTE_HEADER)
        )
        remaining_day = self._parse_non_negative_int(normalized.get(_REMAINING_DAY_HEADER))
        now = self._clock()

        if remaining_minute is not None:
            self._server_remaining_minute = remaining_minute
            if remaining_minute == 0:
                self._minute_blocked_until = max(
                    self._minute_blocked_until, now + self.window_seconds
                )
                logger.warning(
                    "RateLimiter[%s]: сервер сообщил 0 оставшихся запросов на минуту",
                    self.name,
                )

        if remaining_day is not None:
            self._server_remaining_day = remaining_day
            if remaining_day <= 0:
                self._day_exhausted = True
                logger.warning("RateLimiter[%s]: сервер сообщил 0 запросов на сутки", self.name)
            else:
                implied_used = max(0, self.requests_per_day - remaining_day)
                self._daily_count = max(self._daily_count, implied_used)

    def penalize(self, retry_after: float) -> None:
        """Блокирует очередь на `retry_after` секунд (например, после HTTP 429)."""
        now = self._clock()
        wait = max(0.0, float(retry_after))
        self._minute_blocked_until = max(self._minute_blocked_until, now + wait)
        logger.warning("RateLimiter[%s]: пауза %.1f с по требованию сервера", self.name, wait)

    @staticmethod
    def _parse_non_negative_int(value: str | None) -> int | None:
        if value is None:
            return None
        try:
            parsed = int(value.strip())
        except (TypeError, ValueError):
            return None
        return parsed if parsed >= 0 else None
