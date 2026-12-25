"""LLM-суммаризация через OpenAI-совместимый `/chat/completions`.

Любая ошибка (нет ключа, таймаут, лимит, некорректный ответ) приводит к `None`,
чтобы вызывающий код показал fallback на сырой очищенный текст.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from config import (
    DEFAULT_LLM_MODEL,
    LLM_MAX_TOKENS,
    LLM_PATCH_SYSTEM_PROMPT,
    LLM_PATCH_USER_TEMPLATE,
    LLM_SUMMARY_LIMIT,
    LLM_TEMPERATURE,
    LLM_TIMEOUT_SECONDS,
    PATCH_LLM_INPUT_LIMIT,
)
from services.http import HttpClient
from services.rate_limiter import RateLimiter
from utils.errors import ExternalAPIError, RateLimitExceeded
from utils.text import truncate

logger = logging.getLogger(__name__)


class LLMService:
    """Простой клиент чат-модели. Без `api_key` находится в выключенном состоянии."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str = DEFAULT_LLM_MODEL,
        http: HttpClient | None = None,
        requests_per_minute: int = 20,
        requests_per_day: int = 1000,
        timeout_seconds: float = LLM_TIMEOUT_SECONDS,
        max_attempts: int = 2,
        backoff_base: float = 1.0,
        backoff_max: float = 5.0,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self._model = model or DEFAULT_LLM_MODEL
        self._owns_http = http is None
        if http is None:
            limiter = RateLimiter(
                "LLM",
                requests_per_minute=requests_per_minute,
                requests_per_day=requests_per_day,
                max_wait_seconds=30.0,
            )
            http = HttpClient(
                base_url=base_url.rstrip("/"),
                service_name="LLM",
                limiter=limiter,
                timeout=timeout_seconds,
                max_attempts=max_attempts,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
            )
        self._http = http

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def close(self) -> None:
        if self._owns_http:
            await self._http.close()

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int = LLM_MAX_TOKENS,
        temperature: float = LLM_TEMPERATURE,
    ) -> str | None:
        """Запрашивает короткий ответ; при любой ошибке возвращает `None`."""
        if not self._api_key:
            return None
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            payload = await self._http.post_json(
                "/chat/completions",
                json_body=body,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        except (ExternalAPIError, RateLimitExceeded) as exc:
            logger.warning("LLM недоступен (%s) — использую fallback", exc)
            return None
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Неожиданная ошибка при обращении к LLM")
            return None

        try:
            choices = payload["choices"]
            content = choices[0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            logger.warning("LLM вернул неожиданный формат ответа")
            return None
        if not isinstance(content, str):
            return None
        cleaned = content.strip()
        if not cleaned:
            return None
        return truncate(cleaned, LLM_SUMMARY_LIMIT)

    async def summarize_patch(self, *, title: str, version: str | None, text: str) -> str | None:
        """Возвращает краткий пересказ патча или `None` (LLM выключен/ошибка)."""
        if not self._api_key or not text.strip():
            return None
        user_prompt = LLM_PATCH_USER_TEMPLATE.format(
            version=version or "не указана",
            title=title,
            text=truncate(text, PATCH_LLM_INPUT_LIMIT),
        )
        return await self.complete(LLM_PATCH_SYSTEM_PROMPT, user_prompt)
