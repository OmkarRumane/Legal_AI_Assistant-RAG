from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AI Legal Assistant"
    app_env: str = "development"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"

    groq_api_key: str | None = None
    # public deployment: every user brings a key, uploads expire, API docs are off
    public_mode: bool = False
    retention_hours: float = Field(default=24, gt=0)

    # Groq retires models: every AI step failing with NotFoundError -> pick a current one
    # https://console.groq.com/docs/models
    llm_model: str = "openai/gpt-oss-120b"
    # low/medium/high (reasoning models e.g. GPT-OSS); empty = unset
    llm_reasoning_effort: str = "medium"

    embedding_model: str = "BAAI/bge-small-en-v1.5"

    # in-flight cap: parallel review calls burst past Groq's per-minute rate limit
    # llm_max_retries = Groq client's own retries
    llm_max_concurrent_requests: int = Field(default=4, gt=0)
    llm_max_retries: int = Field(default=4, ge=0)
    # rate-limit wait per call; exceeded -> step reported failed
    llm_rate_limit_wait_seconds: float = Field(default=600, ge=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
