"""Runtime settings for the ChargeWatch Bronze / DuckLake batch loader."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from chargewatch.raw.layout import DEFAULT_PREFIX


class LakeSettings(BaseSettings):
    """Configuration for reading raw snapshots and writing to DuckLake.

    All fields come from environment variables prefixed with ``CHARGEWATCH_``.
    Secrets are never hardcoded; ``neon_catalog_url`` may be supplied directly
    through the environment or resolved at runtime from Secret Manager using
    ``neon_secret_resource``.
    """

    model_config = SettingsConfigDict(env_prefix="CHARGEWATCH_", extra="ignore")

    raw_bucket: str = ""
    raw_prefix: str = Field(default=DEFAULT_PREFIX)
    lake_data_path: str = ""
    neon_catalog_url: str = ""
    neon_secret_resource: str = ""
    local_catalog_path: str = ""

    def resolve_catalog_target(self) -> str:
        """Return the DuckLake metadata catalog target (local file or Postgres URL).

        Priority:
        1. ``local_catalog_path`` (offline tests and local development)
        2. ``neon_catalog_url`` (direct Postgres URL from environment)
        3. ``neon_secret_resource`` (fetched on demand from GCP Secret Manager)
        """
        if self.local_catalog_path.strip():
            return self.local_catalog_path.strip()
        if self.neon_catalog_url.strip():
            return self.neon_catalog_url.strip()
        if self.neon_secret_resource.strip():
            return fetch_secret_version(self.neon_secret_resource.strip())
        raise ValueError(
            "No DuckLake catalog configured: set CHARGEWATCH_LOCAL_CATALOG_PATH, "
            "CHARGEWATCH_NEON_CATALOG_URL, or CHARGEWATCH_NEON_SECRET_RESOURCE"
        )


def fetch_secret_version(secret_resource: str) -> str:
    """Fetch a UTF-8 secret value from GCP Secret Manager without logging it."""
    from google.cloud import secretmanager

    client = secretmanager.SecretManagerServiceClient()
    response = client.access_secret_version(request={"name": secret_resource})
    value = response.payload.data.decode("utf-8").strip()
    if not value:
        raise ValueError("Secret Manager returned an empty catalog URL")
    return value
