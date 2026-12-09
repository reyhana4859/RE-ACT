"""Environment-backed application settings."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "RE:ACT API"
    app_env: str = "development"
    database_url: str = "sqlite:///./react.db"
    max_recovery_retries: int = Field(default=3, ge=0)
    max_recovery_actions_per_incident: int = Field(default=5, ge=1)
    recovery_cooldown_seconds: int = Field(default=30, ge=0)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    gemini_timeout_seconds: float = Field(default=10, gt=0, le=120)

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
