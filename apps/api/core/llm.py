"""Shared chat-model client + throttled, retrying invoke.

Parallel LLM calls burst past Groq's per-minute rate limit -> shared semaphore + rate-limit pause.
Backoff + Retry-After: Groq client's own retries (llm_max_retries), not reimplemented here.
"""

import threading
import time
from functools import lru_cache
from typing import Any

from groq import APIConnectionError, InternalServerError, RateLimitError
from langchain_groq import ChatGroq
from loguru import logger

from apps.api.core.config import settings

RETRY_DELAY_SECONDS = 2.0

# Groq client's own retries already exhausted on these -> back off
_TRANSIENT_ERRORS = (RateLimitError, APIConnectionError, InternalServerError)

_llm_semaphore = threading.Semaphore(settings.llm_max_concurrent_requests)

_cooldown_lock = threading.Lock()
_resume_at = 0.0
_stopping = threading.Event()


@lru_cache(maxsize=1)
def get_llm() -> ChatGroq:
    if not settings.groq_api_key:
        raise RuntimeError(
            "GROQ_API_KEY is not set. Add it to .env (see .env.example)."
        )
    options = {}
    if settings.llm_reasoning_effort:
        # GPT-OSS models reject reasoning_format
        options["reasoning_effort"] = settings.llm_reasoning_effort
    return ChatGroq(
        model=settings.llm_model,
        temperature=0,
        max_retries=settings.llm_max_retries,
        timeout=120,
        api_key=settings.groq_api_key,
        **options,
    )


def structured_output(llm: Any, schema: type) -> Any:
    """Strict JSON-schema output, not forced tool calls.

    GPT-OSS models intermittently reject forced tool calls: 400 tool_use_failed.
    `schema` should subclass models.common.LLMOutput.
    """
    return llm.with_structured_output(schema, method="json_schema", strict=True)


def _retry_delay(exc: Exception) -> float:
    if isinstance(exc, _TRANSIENT_ERRORS):
        response = getattr(exc, "response", None)
        retry_after = (
            response.headers.get("retry-after") if response is not None else None
        )
        if retry_after is not None:
            try:
                return max(float(retry_after), 0.0)
            except (TypeError, ValueError):
                pass
        return (
            RETRY_DELAY_SECONDS * 4
        )  # client retries already backed off
    return RETRY_DELAY_SECONDS


def _start_cooldown(delay: float) -> None:
    global _resume_at
    with _cooldown_lock:
        _resume_at = max(_resume_at, time.monotonic() + delay)


def stop_waiting() -> None:
    """Fail rate-limit waits so the API can shut down."""
    _stopping.set()


def resume_waiting() -> None:
    _stopping.clear()


def cooldown_remaining() -> float:
    """Seconds left in the shared rate-limit pause, 0 when not paused."""
    return max(_resume_at - time.monotonic(), 0.0)


def _wait_for_cooldown() -> None:
    while (remaining := _resume_at - time.monotonic()) > 0:
        if _stopping.is_set():
            raise RuntimeError("The API is shutting down")
        time.sleep(min(remaining, 1.0))


def invoke_with_retry(runnable: Any, prompt: str) -> Any:
    """Pipeline LLM calls use this, not `.invoke()`: shared semaphore + rate-limit pause.

    Raises RateLimitError once next wait would pass llm_rate_limit_wait_seconds.
    Other failures retried once.
    """
    deadline = None
    retried = False
    while True:
        with _llm_semaphore:
            _wait_for_cooldown()
            try:
                return runnable.invoke(prompt)
            except RateLimitError as exc:
                delay = max(_retry_delay(exc), RETRY_DELAY_SECONDS)
                now = time.monotonic()
                deadline = deadline or now + settings.llm_rate_limit_wait_seconds
                if now + delay > deadline:
                    raise
                _start_cooldown(delay)
                logger.warning(f"Rate limited; retrying in {delay:.1f}s")
                continue
            except Exception as exc:
                if retried:
                    raise
                retried = True
                delay = _retry_delay(exc)
                logger.warning(
                    f"LLM call failed ({type(exc).__name__}); retrying in {delay:.1f}s"
                )
        time.sleep(delay)
