"""Settings of the API."""

from pathlib import Path

from hub_common.settings import HubSettings


class ApiSettings(HubSettings):
    dashboard_user: str
    dashboard_password: str
    api_key: str
    """For scripts, sent as X-API-Key."""
    alertmanager_url: str = "http://alertmanager:9093"
    dashboard: Path | None = None
    """The built dashboard. Without it, only the API is served."""
