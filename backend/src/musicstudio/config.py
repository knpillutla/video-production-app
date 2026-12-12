from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MUSICSTUDIO_", extra="ignore")
    environment: str = "local"
    auth_mode: str = "local"
    session_secret: str = "local-session-secret-change-before-network-use"
    public_url: str = "http://localhost:3000"
    google_client_id: str = ""
    google_client_secret: str = ""
    database_url: str = "postgresql+psycopg://musicstudio:local@localhost:5432/musicstudio"
    redis_url: str = "redis://localhost:6379/0"
    api_token: str = "local-development-only"
    service_token: str = ""
    workspace_id: str = ""
    api_url: str = "http://localhost:8000"
    media_root: Path = Path("./media")
    storage_backend: str = "local"
    provider_config_file: str = ""
    azure_account_url: str = ""
    azure_container: str = "musicstudio"
    azure_connection_string: str = ""

    @field_validator("database_url")
    @classmethod
    def postgres_only(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("PostgreSQL with psycopg is required; no SQLite fallback")
        return value

    @field_validator("storage_backend")
    @classmethod
    def supported_storage(cls, value: str) -> str:
        if value not in {"local", "azure"}:
            raise ValueError("storage_backend must be local or azure")
        return value

    @model_validator(mode="after")
    def secure_deployment(self):
        if self.auth_mode not in {"local", "google"}:
            raise ValueError("auth_mode must be local or google")
        if self.environment != "local":
            if self.auth_mode != "google" or not self.public_url.startswith("https://"):
                raise ValueError("Non-local deployments require Google authentication and HTTPS")
            if len(self.session_secret) < 32 or self.session_secret.startswith("local-"):
                raise ValueError("Configure a unique session secret")
        if self.environment != "local" and (
            len(self.api_token) < 32 or self.api_token == "local-development-only"
        ):
            raise ValueError("Non-local deployments require a unique API token of at least 32 characters")
        return self


@lru_cache
def settings() -> Settings:
    return Settings()
