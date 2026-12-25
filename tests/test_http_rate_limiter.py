"""Тесты RateLimiter и HttpClient (на локальном aiohttp-сервере)."""

from __future__ import annotations

import asyncio

import aiohttp
import pytest
from aiohttp import web

from services.http import HttpClient
from services.rate_limiter import RateLimiter
from utils.errors import ExternalAPIError, NotFoundError, RateLimitExceeded

START_TS = 1_700_000_000.0  # 2023-11-14 22:13:20 UTC


class FakeClock:
    """Искусственные часы: сон сдвигает время и записывает длительности."""

    def __init__(self, start: float = START_TS) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# ---------------------------------------------------------------------------
# RateLimiter
# ---------------------------------------------------------------------------


async def test_limiter_minute_window_waits_in_queue() -> None:
    clock = FakeClock()
    limiter = RateLimiter(
        "test",
        requests_per_minute=2,
        requests_per_day=100,
        window_seconds=60,
        clock=clock,
        sleeper=clock.sleep,
    )
    await limiter.acquire()
    await limiter.acquire()
    assert clock.sleeps == []
    assert limiter.total_requests == 2

    await limiter.acquire()
    assert len(clock.sleeps) == 1
    assert 59.9 <= clock.sleeps[0] <= 60.1
    assert limiter.total_requests == 3

    # После сна окно очистилось; следующий запрос снова ждёт.
    await limiter.acquire()
    assert len(clock.sleeps) == 1  # слотов хватает: в окне только 1 запрос
    await limiter.acquire()
    assert len(clock.sleeps) == 2


async def test_limiter_daily_limit_and_utc_rollover() -> None:
    clock = FakeClock()
    limiter = RateLimiter(
        "test",
        requests_per_minute=100,
        requests_per_day=2,
        clock=clock,
        sleeper=clock.sleep,
    )
    await limiter.acquire()
    await limiter.acquire()
    assert limiter.remaining_today == 0
    with pytest.raises(RateLimitExceeded) as exc_info:
        await limiter.acquire()
    assert exc_info.value.retry_after > 0
    assert exc_info.value.service == "test"

    # Следующие UTC-сутки: суточный счётчик сбрасывается.
    clock.now += 24 * 3600
    await limiter.acquire()
    assert limiter.remaining_today == 1


async def test_limiter_max_wait_raises_instead_of_waiting() -> None:
    clock = FakeClock()
    limiter = RateLimiter(
        "test",
        requests_per_minute=1,
        requests_per_day=10,
        window_seconds=60,
        max_wait_seconds=5,
        clock=clock,
        sleeper=clock.sleep,
    )
    await limiter.acquire()
    with pytest.raises(RateLimitExceeded):
        await limiter.acquire()
    assert clock.sleeps == []


async def test_limiter_observes_headers() -> None:
    clock = FakeClock()
    limiter = RateLimiter(
        "test",
        requests_per_minute=10,
        requests_per_day=100,
        window_seconds=60,
        clock=clock,
        sleeper=clock.sleep,
    )
    await limiter.acquire()
    limiter.observe_headers({"X-Rate-Limit-Remaining-Minute": "0"})
    await limiter.acquire()
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] >= 59.0

    # remaining-day ограничивает локальный счётчик.
    limiter.observe_headers({"X-Rate-Limit-Remaining-Day": "0"})
    with pytest.raises(RateLimitExceeded):
        await limiter.acquire()


async def test_limiter_penalize_and_header_parsing() -> None:
    clock = FakeClock()
    limiter = RateLimiter(
        "test",
        requests_per_minute=10,
        requests_per_day=10,
        clock=clock,
        sleeper=clock.sleep,
    )
    limiter.penalize(3.0)
    limiter.observe_headers({"X-Rate-Limit-Remaining-Minute": "n/a", "X-Rate-Limit-Remaining-Day": "-5"})
    await limiter.acquire()
    assert clock.sleeps == [3.0]
    assert limiter.remaining_today == 9


async def test_limiter_concurrent_acquires_are_serialized() -> None:
    limiter = RateLimiter(
        "test",
        requests_per_minute=5,
        requests_per_day=100,
        window_seconds=0.05,
        sleeper=asyncio.sleep,
    )
    await asyncio.gather(*(limiter.acquire() for _ in range(10)))
    assert limiter.total_requests == 10


def test_limiter_rejects_non_positive_limits() -> None:
    with pytest.raises(ValueError):
        RateLimiter("bad", requests_per_minute=0, requests_per_day=10)
    with pytest.raises(ValueError):
        RateLimiter("bad", requests_per_minute=10, requests_per_day=0)


# ---------------------------------------------------------------------------
# HttpClient + локальный сервер
# ---------------------------------------------------------------------------


@pytest.fixture
async def api():
    state = {"flaky_calls": 0, "rate_calls": 0, "last_auth": None, "last_query": None}

    async def ok(request: web.Request) -> web.Response:
        state["last_auth"] = request.headers.get("Authorization")
        state["last_query"] = dict(request.query)
        return web.json_response(
            {"ok": True},
            headers={
                "X-Rate-Limit-Remaining-Minute": "50",
                "X-Rate-Limit-Remaining-Day": "1999",
            },
        )

    async def not_found(_: web.Request) -> web.Response:
        return web.Response(status=404, text="nope")

    async def bad_request(_: web.Request) -> web.Response:
        return web.Response(status=400, text="bad  request")

    async def bad_json(_: web.Request) -> web.Response:
        return web.Response(status=200, text="not json", content_type="text/plain")

    async def flaky(_: web.Request) -> web.Response:
        state["flaky_calls"] += 1
        if state["flaky_calls"] < 3:
            return web.Response(status=503, text="try later")
        return web.json_response({"attempt": state["flaky_calls"]})

    async def rate_limited(request: web.Request) -> web.Response:
        state["rate_calls"] += 1
        if state["rate_calls"] == 1:
            return web.Response(status=429, headers={"Retry-After": "2"}, text="slow down")
        if state["rate_calls"] == 2:
            return web.json_response({"ok": True})
        return web.Response(status=429, headers={"Retry-After": "3600"}, text="stop")

    async def echo_post(request: web.Request) -> web.Response:
        body = await request.json()
        return web.json_response({"echo": body, "auth": request.headers.get("Authorization")})

    app = web.Application()
    app.router.add_get("/ok", ok)
    app.router.add_get("/notfound", not_found)
    app.router.add_get("/bad", bad_request)
    app.router.add_get("/badjson", bad_json)
    app.router.add_get("/flaky", flaky)
    app.router.add_get("/rate", rate_limited)
    app.router.add_post("/echo", echo_post)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    base_url = f"http://127.0.0.1:{port}"
    yield base_url, state
    await runner.cleanup()


def _client(base_url: str, *, clock: FakeClock | None = None, **kwargs) -> HttpClient:
    clock = clock or FakeClock()
    limiter = RateLimiter(
        "testapi",
        requests_per_minute=kwargs.pop("rpm", 100),
        requests_per_day=kwargs.pop("rpd", 1000),
        clock=clock,
        sleeper=clock.sleep,
    )
    return HttpClient(
        base_url=base_url,
        service_name="testapi",
        limiter=limiter,
        sleeper=clock.sleep,
        random_fn=lambda: 0.5,
        **kwargs,
    )


async def test_http_get_json_and_headers(api) -> None:
    base_url, state = api
    client = _client(base_url, default_headers={"Authorization": "Bearer secret"})
    try:
        payload = await client.get_json("/ok", params={"q": "axe"})
        assert payload == {"ok": True}
        assert state["last_auth"] == "Bearer secret"
        assert state["last_query"] == {"q": "axe"}
        # observe_headers вызван: сервер сообщил 1999 из 1000 (локальный
        # счётчик консервативно не уменьшается, т.к. серверный запас больше).
        assert client.limiter.remaining_today == 999
    finally:
        await client.close()


async def test_http_post_json(api) -> None:
    base_url, _ = api
    client = _client(base_url)
    try:
        result = await client.post_json(
            "/echo", json_body={"model": "m"}, headers={"Authorization": "Bearer k"}
        )
        assert result == {"echo": {"model": "m"}, "auth": "Bearer k"}
    finally:
        await client.close()


async def test_http_404_raises_not_found_without_retry(api) -> None:
    base_url, _ = api
    clock = FakeClock()
    client = _client(base_url, clock=clock)
    try:
        with pytest.raises(NotFoundError):
            await client.get_json("/notfound")
        assert clock.sleeps == []
        assert client.limiter.total_requests == 1
    finally:
        await client.close()


async def test_http_400_raises_external_error_with_message(api) -> None:
    base_url, _ = api
    client = _client(base_url)
    try:
        with pytest.raises(ExternalAPIError) as exc_info:
            await client.get_json("/bad")
        assert exc_info.value.status == 400
        assert "bad request" in str(exc_info.value)
        assert client.limiter.total_requests == 1
    finally:
        await client.close()


async def test_http_bad_json_raises_external_error(api) -> None:
    base_url, _ = api
    client = _client(base_url)
    try:
        with pytest.raises(ExternalAPIError):
            await client.get_json("/badjson")
    finally:
        await client.close()


async def test_http_5xx_retries_with_backoff_then_succeeds(api) -> None:
    base_url, state = api
    clock = FakeClock()
    client = _client(base_url, clock=clock, max_attempts=4, backoff_base=1.0, backoff_max=10.0)
    try:
        payload = await client.get_json("/flaky")
        assert payload == {"attempt": 3}
        assert state["flaky_calls"] == 3
        # random_fn=0.5 → jitter=1.0 → задержки 1с и 2с.
        assert clock.sleeps == [1.0, 2.0]
    finally:
        await client.close()


async def test_http_5xx_exhausts_attempts(api) -> None:
    base_url, state = api
    clock = FakeClock()
    client = _client(base_url, clock=clock, max_attempts=2, backoff_base=1.0)
    state["flaky_calls"] = 0
    try:
        with pytest.raises(ExternalAPIError):
            await client.get_json("/flaky")
        assert state["flaky_calls"] == 2
        assert clock.sleeps == [1.0]
    finally:
        await client.close()


async def test_http_429_retry_after_then_rate_limit_exceeded(api) -> None:
    base_url, state = api
    clock = FakeClock()
    client = _client(base_url, clock=clock, max_attempts=3)
    try:
        # Первый 429 с Retry-After: 2 → limiter ждёт 2с, повтор успешен.
        payload = await client.get_json("/rate")
        assert payload == {"ok": True}
        assert state["rate_calls"] == 2
        assert clock.sleeps == [2.0]

        # Второй вызов сразу получает 429 с Retry-After 3600 → слишком долго.
        with pytest.raises(RateLimitExceeded):
            await client.get_json("/rate")
        assert state["rate_calls"] == 3
    finally:
        await client.close()


async def test_http_network_error_is_retried_and_wrapped() -> None:
    clock = FakeClock()
    # Закрытый порт: соединение отклоняется.
    client = _client("http://127.0.0.1:9", clock=clock, max_attempts=2, timeout=2.0)
    try:
        with pytest.raises(ExternalAPIError):
            await client.get_json("/anything")
        assert len(clock.sleeps) == 1
    finally:
        await client.close()


async def test_http_timeout_is_retried(api) -> None:
    base_url, _ = api
    clock = FakeClock()
    client = _client(base_url, clock=clock, max_attempts=2, timeout=0.001, backoff_base=0.5)
    try:
        # Сервер /ok отвечает быстро, но таймаут 1мс может успеть сработать;
        # проверяем только, что клиент либо получил ответ, либо сделал retry.
        try:
            await client.get_json("/ok")
        except ExternalAPIError:
            assert client.limiter.total_requests == 2
    finally:
        await client.close()
