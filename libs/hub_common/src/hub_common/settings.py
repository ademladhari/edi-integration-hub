"""Settings that come from environment variables, such as HUB_DATABASE_URL."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class HubSettings(BaseSettings):
    """What every service needs. Services add their own settings to this."""

    model_config = SettingsConfigDict(env_prefix="HUB_", frozen=True)

    database_url: str
    """postgresql+asyncpg://user:password@host:port/database"""
    specs: Path = Path("specs")
    mappings: Path = Path("mappings")
