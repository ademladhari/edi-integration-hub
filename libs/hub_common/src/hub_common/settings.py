"""Settings that come from environment variables, such as HUB_DATABASE_URL."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Enough to reach the database."""

    model_config = SettingsConfigDict(env_prefix="HUB_", frozen=True)

    database_url: str
    """postgresql+asyncpg://user:password@host:port/database"""


class HubSettings(DatabaseSettings):
    """What every service needs. Services add their own settings to this."""

    broker_url: str
    """amqp://user:password@host:port/vhost"""
    specs: Path = Path("specs")
    mappings: Path = Path("mappings")
    archive: Path = Path("data/archive")
    metrics_port: int = 8000

    retry_seconds: float = Field(default=1, gt=0)
    """Wait before a failed delivery is tried again. It grows by this much each time."""
    retry_max_seconds: float = Field(default=10, gt=0)
    delivery_limit: int = Field(default=10, ge=1)
    """Failed tries that are repeated. After one more, the message is dead."""


class SftpSettings(BaseSettings):
    """How the hub reaches the partners' SFTP accounts."""

    model_config = SettingsConfigDict(env_prefix="HUB_SFTP_", frozen=True)

    host: str
    port: int = 22
    key: Path
    known_hosts: Path
