"""One shared chat-model client for the whole API process, plus a throttled, retrying
way to call it.

A full contract review fires many LLM calls at once: risk/obligation/compliance/missing-clauses/
playbook all run in the same LangGraph superstep, and playbook/redline review further
parallelize per rule or per clause. Left unchecked, that can burst well past Groq's
per-minute rate limit even though no single call is doing anything wrong.

Two things keep that in check:
- get_llm() asks the Groq client itself to retry a rate-limited or transient (5xx/timeout)
  request several times (llm_max_retries); the client already backs off between attempts
  and honors the API's Retry-After header, so that work isn't reimplemented here.
- invoke_with_retry() puts every call through a shared semaphore (llm_max_concurrent_requests).
  A rate-limited call is retried until llm_rate_limit_wait_seconds is used up, and the wait
  pauses every other call too. Any other failure is retried once.
"""

import threading
import time
from functools import lru_cache
from typing import Any

from groq import APIConnectionError, InternalServerError, RateLimitError
from langchain_groq import ChatGroq
from loguru import logger

from apps.api.core.config import settings

# Fallback wait before the one extra attempt in invoke_with_retry, when the failure wasn't a
# rate-limit/transient API error with its own Retry-After to honor (e.g. the model returned
# something that didn't validate) and a second try means asking the model again, not backing off.
RETRY_DELAY_SECONDS = 2.0

# Errors where the Groq client's own retries (see get_llm) have already been exhausted, so this
# one extra attempt should back off (via Retry-After if given) rather than retry immediately.
_RATE_LIMITED_ERRORS = (RateLimitError, APIConnectionError, InternalServerError)

_llm_semaphore = threading.Semaphore(settings.llm_max_concurrent_requests)

_cooldown_lock = threading.Lock()
_resume_at = 0.0


@lru_cache(maxsize=1)
def get_llm() -> ChatGroq:
    if not settings.groq_api_key:
        raise RuntimeError(
            "GROQ_API_KEY is not set. Add it to .env (see .env.example)."
        )
    options = {}
    if settings.llm_reasoning_effort:
        # GPT-OSS models take reasoning_effort (low/medium/high); they reject reasoning_format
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
    """A runnable whose .invoke(prompt) returns a validated instance of `schema`.

    Uses Groq's strict JSON-schema structured outputs (constrained decoding) instead of
    forced tool calls: GPT-OSS models intermittently reject forced tool calls with
    400 tool_use_failed. Models the LLM fills in should subclass models.common.LLMOutput.
    """
    return llm.with_structured_output(schema, method="json_schema", strict=True)


def _retry_delay(exc: Exception) -> float:
    """How long to wait before the one extra attempt in invoke_with_retry."""
    if isinstance(exc, _RATE_LIMITED_ERRORS):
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
        )  # the client's own retries already backed off; wait longer
    return RETRY_DELAY_SECONDS


def _start_cooldown(delay: float) -> None:
    global _resume_at
    with _cooldown_lock:
        _resume_at = max(_resume_at, time.monotonic() + delay)


def _wait_for_cooldown() -> None:
    while (remaining := _resume_at - time.monotonic()) > 0:
        time.sleep(remaining)


def invoke_with_retry(runnable: Any, prompt: str) -> Any:
    """Call `runnable.invoke(prompt)` through the shared concurrency limit, with retries.

    Every LLM call in the pipeline should go through this (not `.invoke()` directly) so the
    semaphore and the rate-limit pause apply to it. A rate-limited call raises once the next
    wait would pass llm_rate_limit_wait_seconds; other failures are retried once.
    """
    deadline = None
    retried = False
    while True:
        _wait_for_cooldown()
        with _llm_semaphore:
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
