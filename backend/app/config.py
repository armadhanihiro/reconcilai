from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    app_name: str = "ReconcilAI"
    app_version: str = "0.1.0"
    environment: str = "development"
    database_url: str = f"sqlite+aiosqlite:///{(DATA_DIR / 'reconcilai.db').as_posix()}"
    gemini_api_key: str = ""
    gemini_model: str = ""
    gemini_request_timeout_seconds: float = 30.0
    gemini_temperature: float = 0.1
    gemini_max_output_tokens: int = 8192
    gemini_fallback_model: str = "gemini-3.1-flash-lite"
    gemini_max_retries: int = 2
    gemini_retry_base_delay_seconds: float = 1.0
    gemini_model_pricing: dict[str, dict[str, float]] = {}
    worker_interval_seconds: float = 0.5
    job_lease_seconds: int = 30
    agent_max_steps: int = 20
    agent_max_recovery_actions: int = 5
    agent_timeout_seconds: int = 120

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )


settings = Settings()
