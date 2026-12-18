"""Bronze and M3 contract lake processing over the ChargeWatch raw archive."""

from chargewatch_lake.bronze import (
    DayLoadResult,
    GCSRawStore,
    LocalRawStore,
    RawStore,
    bronze_status,
    load_day,
)
from chargewatch_lake.catalog import (
    CatalogConfigError,
    connect_ducklake,
    init_bronze_schema,
    init_lake_schemas,
    init_quarantine_schema,
    redact_catalog_uri,
    validate_postgres_catalog_url,
)
from chargewatch_lake.contracts import (
    ContractViolationError,
    DisjointFeedsContractError,
    ViolationRecord,
    validate_raw_envelope,
)
from chargewatch_lake.extract import (
    BronzeExtractError,
    DynamicEvseRow,
    ExtractResult,
    StaticEvseRow,
    StaticLocationRow,
    extract_dynamic,
    extract_static,
)
from chargewatch_lake.settings import LakeSettings
from chargewatch_lake.validate import DayValidationResult, validate_day
from chargewatch_raw.layout import RawObject, iter_raw_objects, listing_prefix

__all__ = [
    "BronzeExtractError",
    "CatalogConfigError",
    "ContractViolationError",
    "DayLoadResult",
    "DayValidationResult",
    "DisjointFeedsContractError",
    "DynamicEvseRow",
    "ExtractResult",
    "GCSRawStore",
    "LakeSettings",
    "LocalRawStore",
    "RawObject",
    "RawStore",
    "StaticEvseRow",
    "StaticLocationRow",
    "ViolationRecord",
    "bronze_status",
    "connect_ducklake",
    "extract_dynamic",
    "extract_static",
    "init_bronze_schema",
    "init_lake_schemas",
    "init_quarantine_schema",
    "iter_raw_objects",
    "listing_prefix",
    "load_day",
    "redact_catalog_uri",
    "validate_day",
    "validate_postgres_catalog_url",
    "validate_raw_envelope",
]
