import threading
from unittest.mock import MagicMock, patch

import httpx
import pytest
from groq import APIConnectionError, InternalServerError, RateLimitError

from apps.api.core import llm
from apps.api.core.config import Settings


def build(**settings):
    llm.get_llm.cache_clear()
    with (
        patch.object(llm, "settings", Settings(groq_api_key="test-key", **settings)),
        patch.object(llm, "ChatGroq") as chat,
    ):
        llm.get_llm()
    llm.get_llm.cache_clear()
    return chat.call_args.kwargs


def test_default_model_is_current_and_uses_reasoning_effort():
    kwargs = build()
    assert kwargs["model"] == "openai/gpt-oss-120b"
    assert kwargs["reasoning_effort"] == "medium"
    assert "reasoning_format" not in kwargs  # GPT-OSS models reject it


def test_model_and_effort_can_be_overridden_or_disabled():
    kwargs = build(llm_model="qwen/qwen3.8-27b", llm_reasoning_effort="")
    assert kwargs["model"] == "qwen/qwen3.8-27b"
    assert "reasoning_effort" not in kwargs


def test_max_retries_defaults_to_settings_and_is_overridable():
    assert build()["max_retries"] == 4
    assert build(llm_max_retries=10)["max_retries"] == 10


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(llm, "time", fake)
    monkeypatch.setattr(llm, "_throttles", {})
    return fake


def rate_limit_error(retry_after: str | None = None) -> RateLimitError:
    headers = {"retry-after": retry_after} if retry_after else {}
    request = httpx.Request("POST", "https://api.groq.com/x")
    response = httpx.Response(429, headers=headers, request=request)
    return RateLimitError("rate limited", response=response, body=None)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_DELAY_SECONDS", 0)


def test_invoke_with_retry_returns_first_success():
    runnable = MagicMock()
    runnable.invoke.return_value = "ok"
    assert llm.invoke_with_retry(runnable, "prompt") == "ok"
    assert runnable.invoke.call_count == 1


def test_invoke_with_retry_asks_once_more_on_failure():
    runnable = MagicMock()
    runnable.invoke.side_effect = [rate_limit_error(), "ok"]
    assert llm.invoke_with_retry(runnable, "prompt") == "ok"
    assert runnable.invoke.call_count == 2


def test_invoke_with_retry_raises_once_the_retry_also_fails():
    runnable = MagicMock()
    exc = ValueError("still invalid")
    runnable.invoke.side_effect = [exc, exc]
    with pytest.raises(ValueError):
        llm.invoke_with_retry(runnable, "prompt")
    assert runnable.invoke.call_count == 2


def test_retry_delay_honors_the_api_retry_after_header():
    assert llm._retry_delay(rate_limit_error(retry_after="7")) == 7.0


def test_retry_delay_falls_back_to_backoff_without_a_header(monkeypatch):
    # no retry-after: client already backed off -> wait longer than a validation retry
    monkeypatch.setattr(llm, "RETRY_DELAY_SECONDS", 2.0)
    assert llm._retry_delay(rate_limit_error()) > 2.0
    assert (
        llm._retry_delay(APIConnectionError(request=httpx.Request("POST", "https://x")))
        > 2.0
    )


def test_retry_delay_is_short_for_a_non_transient_error():
    assert llm._retry_delay(ValueError("bad schema")) == llm.RETRY_DELAY_SECONDS


def test_invoke_with_retry_releases_its_slot():
    runnable = MagicMock()
    runnable.invoke.side_effect = [rate_limit_error(), "ok"]
    assert llm.invoke_with_retry(runnable, "prompt") == "ok"
    assert llm._throttle("").semaphore._value == llm.settings.llm_max_concurrent_requests


def test_internal_server_error_is_treated_as_transient():
    runnable = MagicMock()
    err = InternalServerError(
        "down",
        response=httpx.Response(500, request=httpx.Request("POST", "https://x")),
        body=None,
    )
    runnable.invoke.side_effect = [err, "ok"]
    assert llm.invoke_with_retry(runnable, "prompt") == "ok"


def test_rate_limited_call_keeps_waiting_until_it_succeeds(clock):
    runnable = MagicMock()
    runnable.invoke.side_effect = [rate_limit_error("20")] * 5 + ["ok"]
    assert llm.invoke_with_retry(runnable, "prompt") == "ok"
    assert sum(clock.sleeps) == 100


def test_rate_limited_call_gives_up_after_the_wait_budget(clock, monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_rate_limit_wait_seconds", 50)
    runnable = MagicMock()
    runnable.invoke.side_effect = rate_limit_error("20")
    with pytest.raises(RateLimitError):
        llm.invoke_with_retry(runnable, "prompt")
    assert sum(clock.sleeps) == 40


def test_retry_after_longer_than_the_budget_fails_without_pausing_others(clock):
    runnable = MagicMock()
    runnable.invoke.side_effect = rate_limit_error("3600")
    with pytest.raises(RateLimitError):
        llm.invoke_with_retry(runnable, "prompt")
    assert clock.sleeps == []
    assert llm._throttle("").resume_at == 0.0


def test_a_rate_limit_pause_applies_to_other_calls(clock):
    llm._start_cooldown(12)
    runnable = MagicMock()
    runnable.invoke.return_value = "ok"
    assert llm.invoke_with_retry(runnable, "prompt") == "ok"
    assert sum(clock.sleeps) == 12


def test_stopping_ends_a_rate_limit_wait(clock, monkeypatch):
    monkeypatch.setattr(llm, "_stopping", threading.Event())
    llm._start_cooldown(600)
    llm.stop_waiting()
    runnable = MagicMock()
    with pytest.raises(RuntimeError, match="shutting down"):
        llm.invoke_with_retry(runnable, "prompt")
    assert clock.sleeps == []
    runnable.invoke.assert_not_called()


def test_cooldown_remaining_counts_down(clock):
    assert llm.cooldown_remaining() == 0.0
    llm._start_cooldown(30)
    clock.now += 12
    assert llm.cooldown_remaining() == 18.0


def test_one_keys_rate_limit_does_not_pause_another(clock):
    llm._start_cooldown(600, "first")
    runnable = MagicMock()
    runnable.invoke.return_value = "ok"
    assert llm.invoke_with_retry(llm.Throttled(runnable, "second"), "prompt") == "ok"
    assert clock.sleeps == []


def test_public_mode_never_uses_the_server_key(monkeypatch):
    monkeypatch.setattr(llm, "settings", Settings(groq_api_key="server", public_mode=True))
    llm.get_llm.cache_clear()
    with pytest.raises(RuntimeError, match="Enter your Groq API key"):
        llm.get_llm()
    assert llm.resolve_key("mine") == "mine"
