"""Shared chat-model client + throttled, retrying invoke.

Parallel LLM calls burst past Groq's per-minute rate limit -> semaphore + rate-limit pause,
both per API key, so one user's limit never stalls another.
Backoff + Retry-After: Groq client's own retries (llm_max_retries), not reimplemented here.
"""

import hashlib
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

_throttle_lock = threading.Lock()
_stopping = threading.Event()


class Throttle:
    def __init__(self):
        self.semaphore = threading.Semaphore(settings.llm_max_concurrent_requests)
        self.resume_at = 0.0


_throttles: dict[str, Throttle] = {}


def _throttle(bucket: str) -> Throttle:
    with _throttle_lock:
        return _throttles.setdefault(bucket, Throttle())


def resolve_key(api_key: str | None = None) -> str | None:
    """The caller's key, else the server's own unless the app is public."""
    return api_key or (None if settings.public_mode else settings.groq_api_key)


def key_bucket(api_key: str | None) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()[:16] if api_key else ""


@lru_cache(maxsize=64)
def get_llm(api_key: str | None = None) -> ChatGroq:
    key = resolve_key(api_key)
    if not key:
        raise RuntimeError(
            "Enter your Groq API key."
            if settings.public_mode
            else "GROQ_API_KEY is not set. Add it to .env (see .env.example)."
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
        api_key=key,
        **options,
    )


class Throttled:
    """A runnable together with the rate-limit bucket of the key it calls Groq with."""

    def __init__(self, runnable: Any, bucket: str):
        self.runnable = runnable
        self.bucket = bucket

    def invoke(self, prompt: str) -> Any:
        return self.runnable.invoke(prompt)


def structured_output(llm: Any, schema: type) -> Any:
    """Strict JSON-schema output, not forced tool calls.

    GPT-OSS models intermittently reject forced tool calls: 400 tool_use_failed.
    `schema` should subclass models.common.LLMOutput.
    """
    secret = getattr(llm, "groq_api_key", None)
    key = secret.get_secret_value() if hasattr(secret, "get_secret_value") else None
    runnable = llm.with_structured_output(schema, method="json_schema", strict=True)
    return Throttled(runnable, key_bucket(key if isinstance(key, str) else None))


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


def _start_cooldown(delay: float, bucket: str = "") -> None:
    throttle = _throttle(bucket)
    with _throttle_lock:
        throttle.resume_at = max(throttle.resume_at, time.monotonic() + delay)


def stop_waiting() -> None:
    """Fail rate-limit waits so the API can shut down."""
    _stopping.set()


def resume_waiting() -> None:
    _stopping.clear()


def cooldown_remaining(bucket: str = "") -> float:
    """Seconds left in that key's rate-limit pause, 0 when not paused."""
    return max(_throttle(bucket).resume_at - time.monotonic(), 0.0)


def _wait_for_cooldown(throttle: Throttle) -> None:
    while (remaining := throttle.resume_at - time.monotonic()) > 0:
        if _stopping.is_set():
            raise RuntimeError("The API is shutting down")
        time.sleep(min(remaining, 1.0))


def invoke_with_retry(runnable: Any, prompt: str) -> Any:
    """Pipeline LLM calls use this, not `.invoke()`: per-key semaphore + rate-limit pause.

    Raises RateLimitError once next wait would pass llm_rate_limit_wait_seconds.
    Other failures retried once.
    """
    bucket = runnable.bucket if isinstance(runnable, Throttled) else ""
    throttle = _throttle(bucket)
    deadline = None
    retried = False
    while True:
        with throttle.semaphore:
            _wait_for_cooldown(throttle)
            try:
                return runnable.invoke(prompt)
            except RateLimitError as exc:
                delay = max(_retry_delay(exc), RETRY_DELAY_SECONDS)
                now = time.monotonic()
                deadline = deadline or now + settings.llm_rate_limit_wait_seconds
                if now + delay > deadline:
                    raise
                _start_cooldown(delay, bucket)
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
