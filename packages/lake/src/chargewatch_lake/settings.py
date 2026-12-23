"""Runtime settings for the ChargeWatch Bronze / DuckLake batch loader."""

from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from chargewatch_lake.catalog import is_postgres_url, validate_postgres_catalog_url
from chargewatch_raw.layout import DEFAULT_PREFIX


def _gcs_bucket_from_uri(uri: str) -> str | None:
    stripped = uri.strip()
    if not stripped.startswith("gs://"):
        return None
    remainder = stripped.removeprefix("gs://")
    bucket = remainder.split("/", 1)[0].strip()
    return bucket or None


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
    neon_catalog_url: SecretStr = Field(default=SecretStr(""))
    neon_secret_resource: str = ""
    gold_secret_resource: str = ""
    local_catalog_path: str = ""

    def ensure_distinct_gcs_buckets(self) -> None:
        """Fail closed when raw_bucket and lake_data_path target the same GCS bucket."""
        raw = self.raw_bucket.strip()
        lake_bucket = _gcs_bucket_from_uri(self.lake_data_path)
        if raw and lake_bucket and raw == lake_bucket:
            raise ValueError(
                "CHARGEWATCH_RAW_BUCKET and CHARGEWATCH_LAKE_DATA_PATH must target "
                "distinct GCS buckets so lake writes never touch the raw bucket"
            )

    def resolve_catalog_target(self) -> str:
        """Return the DuckLake metadata catalog target (local file or Postgres URL).

        Priority:
        1. ``local_catalog_path`` (offline tests and local development)
        2. ``neon_catalog_url`` (direct Postgres URL from environment)
        3. ``neon_secret_resource`` (fetched on demand from GCP Secret Manager)
        """
        if self.local_catalog_path.strip():
            return self.local_catalog_path.strip()
        direct_url = self.neon_catalog_url.get_secret_value().strip()
        if direct_url:
            return direct_url
        if self.neon_secret_resource.strip():
            return fetch_secret_version(self.neon_secret_resource.strip())
        raise ValueError(
            "No DuckLake catalog configured: set CHARGEWATCH_LOCAL_CATALOG_PATH, "
            "CHARGEWATCH_NEON_CATALOG_URL, or CHARGEWATCH_NEON_SECRET_RESOURCE"
        )

    def resolve_gold_target(self, catalog_target: str) -> str:
        """Return the Postgres URL of Gold, or ``catalog_target`` when the catalog is local.

        A local run keeps Gold beside its catalog, so it cannot write to the shared Gold.
        """
        if not is_postgres_url(catalog_target):
            return catalog_target
        resource = self.gold_secret_resource.strip()
        if not resource:
            raise ValueError(
                "No Gold database configured. Set CHARGEWATCH_GOLD_SECRET_RESOURCE to the "
                "secret that holds its connection string"
            )
        return validate_postgres_catalog_url(fetch_secret_version(resource))


def fetch_secret_version(secret_resource: str) -> str:
    """Fetch a UTF-8 secret value from GCP Secret Manager without logging it."""
    from google.cloud import secretmanager

    client = secretmanager.SecretManagerServiceClient()
    response = client.access_secret_version(request={"name": secret_resource})
    value = response.payload.data.decode("utf-8").strip()
    if not value:
        raise ValueError("Secret Manager returned an empty catalog URL")
    return value
