from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AI Legal Assistant"
    app_env: str = "development"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"

    # API Keys
    groq_api_key: str | None = None

    # LLM used by the agents. Groq retires models regularly: if every AI step fails with
    # NotFoundError, pick a current model from https://console.groq.com/docs/models
    llm_model: str = "openai/gpt-oss-120b"
    # low / medium / high for reasoning models such as GPT-OSS; empty to leave unset
    llm_reasoning_effort: str = "medium"

    # A full review fires many LLM calls at once (risk/obligation/compliance/missing-clauses/
    # playbook run in parallel, playbook and redlines also parallelize per-rule/per-clause), which
    # can burst past Groq's per-minute rate limit. llm_max_concurrent_requests caps how many of
    # those calls are in flight at once; llm_max_retries is how many times the Groq client itself
    # retries a rate-limited/transient request (it already backs off and honors Retry-After).
    llm_max_concurrent_requests: int = Field(default=4, gt=0)
    llm_max_retries: int = Field(default=4, ge=0)
    # How long one call keeps waiting out rate limits before its step is reported as failed
    llm_rate_limit_wait_seconds: float = Field(default=600, ge=0)

    # Modern Pydantic V2 configuration
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # Useful if you have extra stuff in your .env
    )


settings = Settings()
