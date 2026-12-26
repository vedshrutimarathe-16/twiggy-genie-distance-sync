"""LLM adapter supporting deterministic FakeProvider and OpenRouterProvider (with 429 retries)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings


@dataclass
class LLMResult:
    provider: str
    model: str
    text: str
    latency_ms: int
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    error: str | None = None


class OpenRouterProvider:
    """Thin async OpenRouter chat-completions client with HTTP 429 backoff and timeout safety."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def configured(self) -> bool:
        return bool(self.settings.openrouter_api_key)

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
        max_tokens: int = 300,
    ) -> LLMResult:
        if not self.configured:
            return LLMResult(
                provider="openrouter",
                model=self.settings.openrouter_model,
                text="",
                latency_ms=0,
                error="OPENROUTER_API_KEY is not configured.",
            )

        url = f"{self.settings.openrouter_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/twiggy-genie",
            "X-Title": "Twiggy Genie",
        }
        payload: dict[str, Any] = {
            "model": self.settings.openrouter_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        start = time.perf_counter()
        last_error: str | None = None
        attempts = max(1, self.settings.openrouter_max_retries + 1)
        async with httpx.AsyncClient(timeout=self.settings.openrouter_timeout_seconds) as client:
            for attempt in range(attempts):
                try:
                    resp = await client.post(url, headers=headers, json=payload)
                    if resp.status_code == 429 and attempt < attempts - 1:
                        retry_after = float(resp.headers.get("Retry-After", str(2 ** attempt)))
                        await asyncio.sleep(min(retry_after, 10.0))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    text = str(data["choices"][0]["message"]["content"] or "").strip()
                    usage = data.get("usage") or {}
                    elapsed = int((time.perf_counter() - start) * 1000)
                    return LLMResult(
                        provider="openrouter",
                        model=str(data.get("model") or self.settings.openrouter_model),
                        text=text,
                        latency_ms=elapsed,
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or 0),
                        cost_usd=float(usage.get("cost") or 0.0),
                    )
                except (httpx.TimeoutException, httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                    last_error = f"{type(exc).__name__}: {str(exc)[:180]}"
                    if attempt < attempts - 1:
                        await asyncio.sleep(min(1.5 * (attempt + 1), 5.0))

        elapsed = int((time.perf_counter() - start) * 1000)
        return LLMResult(
            provider="openrouter",
            model=self.settings.openrouter_model,
            text="",
            latency_ms=elapsed,
            error=last_error or "Unknown OpenRouter error",
        )
