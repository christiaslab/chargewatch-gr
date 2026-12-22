"""Two-tier Pydantic v2 contracts for ChargeWatch OCPI feeds and Bronze entities."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from chargewatch_lake.extract import BronzeExtractError, read_raw_document
from chargewatch_raw.layout import Feed

OCPI_STATUS_VALUES = frozenset(
    {
        "AVAILABLE",
        "BLOCKED",
        "CHARGING",
        "INOPERATIVE",
        "OUTOFORDER",
        "PLANNED",
        "REMOVED",
        "RESERVED",
        "UNKNOWN",
    }
)
OCPI_POWER_TYPES = frozenset(
    {
        "AC_1_PHASE",
        "AC_2_PHASE",
        "AC_2_PHASE_SPLIT",
        "AC_3_PHASE",
        "DC",
    }
)
GREECE_LAT_RANGE = (34.5, 42.0)
GREECE_LON_RANGE = (19.0, 30.0)
_MAX_OBSERVED_LEN = 200

__all__ = [
    "ContractViolationError",
    "DisjointFeedsContractError",
    "DynamicEvseContract",
    "DynamicTariffEntry",
    "FeedEnvelope",
    "GREECE_LAT_RANGE",
    "GREECE_LON_RANGE",
    "OCPI_POWER_TYPES",
    "OCPI_STATUS_VALUES",
    "StaticConnectorSpec",
    "StaticEvseContract",
    "StaticLocationContract",
    "ViolationRecord",
    "check_dynamic_evse",
    "check_static_evse",
    "check_static_location",
    "normalize_status",
    "validate_raw_envelope",
]


class ContractViolationError(ValueError):
    """Tier 1 fail-closed structural drift that halts M3 validation."""


class DisjointFeedsContractError(ContractViolationError):
    """Static and dynamic feeds share zero location_id values for the day."""


@dataclass(frozen=True)
class ViolationRecord:
    """One Tier 2 data-quality defect routed to cw.quarantine.contract_violations."""

    feed: Literal["dynamic", "static"]
    entity_type: Literal["location", "evse"]
    rule: str
    location_id: str
    evse_uid: str | None
    party_id: str | None
    observed_value: str | None
    detail: str
    occurrence_count: int = 1


class FeedEnvelope(BaseModel):
    model_config = ConfigDict(extra="allow")

    Locations: list[Any]


class StaticConnectorSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    standard: str | None = None
    format: str | None = None
    power_type: str | None = None
    max_voltage: float | None = None
    max_amperage: float | None = None
    max_electric_power: float | None = None


class DynamicTariffEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    connector_id: str | None = None
    tariffs: list[Any] | dict[str, Any]


class StaticLocationContract(BaseModel):
    model_config = ConfigDict(extra="allow")

    location_id: str
    party_id: str | None = None
    publish: bool | None = None
    publish_conflict: bool = False
    latitude: float | None = None
    longitude: float | None = None


class StaticEvseContract(BaseModel):
    model_config = ConfigDict(extra="allow")

    location_id: str
    evse_uid: str
    party_id: str | None = None
    connector_count: int
    connectors_json: str | None = None


class DynamicEvseContract(BaseModel):
    model_config = ConfigDict(extra="allow")

    location_id: str
    evse_uid: str
    party_id: str | None = None
    status: str | None = None
    connector_count: int
    has_tariff: bool = False
    tariffs_json: str | None = None


def _truncate(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= _MAX_OBSERVED_LEN else text[: _MAX_OBSERVED_LEN - 3] + "..."


def normalize_status(value: str | None) -> str | None:
    """Strip and upper-case a status; ``None`` when nothing is left."""
    if value is None:
        return None
    return value.strip().upper() or None


def _usable_key(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, str | int) and bool(str(value).strip())


def validate_raw_envelope(feed: Feed, zip_bytes: bytes) -> None:
    """Validate raw OCPI archive structure with Pydantic; raises on Tier 1 drift."""
    try:
        document = read_raw_document(zip_bytes)
    except BronzeExtractError as exc:
        raise ContractViolationError(f"{feed} raw archive unreadable: {exc}") from exc

    try:
        envelope = FeedEnvelope.model_validate(document)
    except ValidationError as exc:
        raise ContractViolationError(
            f"{feed} raw envelope schema drift: {exc.errors()[0]['msg']}"
        ) from exc

    locations = envelope.Locations
    if not locations:
        raise ContractViolationError(f"{feed} raw envelope has empty 'Locations' list")

    usable_locations = 0
    has_publish_key = False
    has_evses_list = False
    evse_dicts_seen = 0
    has_evse_uid = False
    has_dynamic_status = False

    for loc in locations:
        if not isinstance(loc, dict) or not _usable_key(loc.get("id")):
            continue
        usable_locations += 1
        if feed == "static" and "publish" in loc:
            has_publish_key = True
        evses = loc.get("evses")
        if isinstance(evses, list):
            has_evses_list = True
            for evse in evses:
                if not isinstance(evse, dict):
                    continue
                evse_dicts_seen += 1
                if _usable_key(evse.get("uid")):
                    has_evse_uid = True
                if feed == "dynamic" and "status" in evse:
                    has_dynamic_status = True

    if usable_locations == 0:
        raise ContractViolationError(f"{feed} raw envelope lists no locations with usable 'id'")
    if feed == "static" and not has_publish_key:
        raise ContractViolationError("static raw envelope has no location carrying 'publish'")
    if not has_evses_list:
        raise ContractViolationError(f"{feed} raw envelope has no location with an 'evses' list")
    if feed == "dynamic" and evse_dicts_seen == 0:
        raise ContractViolationError("dynamic raw envelope lists no EVSE")
    if evse_dicts_seen > 0 and not has_evse_uid:
        raise ContractViolationError(f"{feed} raw envelope has no EVSE carrying usable 'uid'")
    if feed == "dynamic" and not has_dynamic_status:
        raise ContractViolationError("dynamic raw envelope has no EVSE carrying 'status'")


def check_static_location(record: dict[str, Any]) -> list[ViolationRecord]:
    """Validate one Bronze static location row against Tier 2 contract rules."""
    loc = StaticLocationContract.model_validate(record)
    violations: list[ViolationRecord] = []

    if loc.publish_conflict:
        violations.append(
            ViolationRecord(
                feed="static",
                entity_type="location",
                rule="publish_conflict",
                location_id=loc.location_id,
                evse_uid=None,
                party_id=loc.party_id,
                observed_value="true/false",
                detail="duplicate static location entries carry conflicting publish flags",
            )
        )

    if (loc.latitude is None) != (loc.longitude is None):
        violations.append(
            ViolationRecord(
                feed="static",
                entity_type="location",
                rule="incomplete_coords",
                location_id=loc.location_id,
                evse_uid=None,
                party_id=loc.party_id,
                observed_value=_truncate(f"{loc.latitude},{loc.longitude}"),
                detail="only one coordinate of (latitude, longitude) is present",
            )
        )
    elif loc.latitude is not None and loc.longitude is not None:
        in_lat = GREECE_LAT_RANGE[0] <= loc.latitude <= GREECE_LAT_RANGE[1]
        in_lon = GREECE_LON_RANGE[0] <= loc.longitude <= GREECE_LON_RANGE[1]
        if not (in_lat and in_lon):
            violations.append(
                ViolationRecord(
                    feed="static",
                    entity_type="location",
                    rule="coords_out_of_greece",
                    location_id=loc.location_id,
                    evse_uid=None,
                    party_id=loc.party_id,
                    observed_value=_truncate(f"{loc.latitude},{loc.longitude}"),
                    detail="coordinates fall outside Greece bounding box",
                )
            )

    return violations


def check_static_evse(record: dict[str, Any]) -> list[ViolationRecord]:
    """Validate one Bronze static EVSE row against Tier 2 contract rules."""
    evse = StaticEvseContract.model_validate(record)
    violations: list[ViolationRecord] = []
    if evse.connectors_json is None:
        return violations

    try:
        parsed = json.loads(evse.connectors_json)
    except ValueError as exc:
        violations.append(
            ViolationRecord(
                feed="static",
                entity_type="evse",
                rule="invalid_connectors_json",
                location_id=evse.location_id,
                evse_uid=evse.evse_uid,
                party_id=evse.party_id,
                observed_value=_truncate(evse.connectors_json),
                detail=f"connectors_json is not valid JSON: {exc}",
            )
        )
        return violations

    if not isinstance(parsed, list):
        violations.append(
            ViolationRecord(
                feed="static",
                entity_type="evse",
                rule="invalid_connectors_json",
                location_id=evse.location_id,
                evse_uid=evse.evse_uid,
                party_id=evse.party_id,
                observed_value=_truncate(evse.connectors_json),
                detail="connectors_json must be a JSON list",
            )
        )
        return violations

    for item in parsed:
        try:
            spec = StaticConnectorSpec.model_validate(item)
        except ValidationError as exc:
            violations.append(
                ViolationRecord(
                    feed="static",
                    entity_type="evse",
                    rule="invalid_connectors_json",
                    location_id=evse.location_id,
                    evse_uid=evse.evse_uid,
                    party_id=evse.party_id,
                    observed_value=_truncate(item),
                    detail=f"invalid connector spec: {exc.errors()[0]['msg']}",
                )
            )
            continue

        if spec.power_type is not None and spec.power_type not in OCPI_POWER_TYPES:
            violations.append(
                ViolationRecord(
                    feed="static",
                    entity_type="evse",
                    rule="invalid_power_type",
                    location_id=evse.location_id,
                    evse_uid=evse.evse_uid,
                    party_id=evse.party_id,
                    observed_value=_truncate(spec.power_type),
                    detail="power_type is not a recognised OCPI power type",
                )
            )

        for field_name, value in (
            ("max_voltage", spec.max_voltage),
            ("max_amperage", spec.max_amperage),
            ("max_electric_power", spec.max_electric_power),
        ):
            if value is not None and value < 0:
                violations.append(
                    ViolationRecord(
                        feed="static",
                        entity_type="evse",
                        rule="negative_connector_rating",
                        location_id=evse.location_id,
                        evse_uid=evse.evse_uid,
                        party_id=evse.party_id,
                        observed_value=_truncate(f"{field_name}={value}"),
                        detail=f"connector {field_name} must be non-negative",
                    )
                )

    return violations


def check_dynamic_evse(
    record: dict[str, Any],
    *,
    occurrence_count: int = 1,
) -> list[ViolationRecord]:
    """Validate one distinct dynamic Bronze tuple against Tier 2 contract rules."""
    evse = DynamicEvseContract.model_validate(record)
    violations: list[ViolationRecord] = []

    status = normalize_status(evse.status)
    if status is None:
        violations.append(
            ViolationRecord(
                feed="dynamic",
                entity_type="evse",
                rule="missing_status",
                location_id=evse.location_id,
                evse_uid=evse.evse_uid,
                party_id=evse.party_id,
                observed_value=_truncate(evse.status),
                detail="dynamic EVSE status is missing or blank",
                occurrence_count=occurrence_count,
            )
        )
    elif status not in OCPI_STATUS_VALUES:
        violations.append(
            ViolationRecord(
                feed="dynamic",
                entity_type="evse",
                rule="unknown_status",
                location_id=evse.location_id,
                evse_uid=evse.evse_uid,
                party_id=evse.party_id,
                observed_value=_truncate(evse.status),
                detail="dynamic EVSE status is not a recognised OCPI status",
                occurrence_count=occurrence_count,
            )
        )
    elif evse.status != status:
        violations.append(
            ViolationRecord(
                feed="dynamic",
                entity_type="evse",
                rule="status_format",
                location_id=evse.location_id,
                evse_uid=evse.evse_uid,
                party_id=evse.party_id,
                observed_value=_truncate(evse.status),
                detail=f"status is read as {status} after trimming and upper-casing",
                occurrence_count=occurrence_count,
            )
        )

    if evse.connector_count < 0:
        violations.append(
            ViolationRecord(
                feed="dynamic",
                entity_type="evse",
                rule="negative_connector_count",
                location_id=evse.location_id,
                evse_uid=evse.evse_uid,
                party_id=evse.party_id,
                observed_value=str(evse.connector_count),
                detail="connector_count must be non-negative",
                occurrence_count=occurrence_count,
            )
        )

    if evse.has_tariff:
        tariff_problem = _tariff_json_problem(evse.tariffs_json)
        if tariff_problem is not None:
            violations.append(
                ViolationRecord(
                    feed="dynamic",
                    entity_type="evse",
                    rule="invalid_tariffs_json",
                    location_id=evse.location_id,
                    evse_uid=evse.evse_uid,
                    party_id=evse.party_id,
                    observed_value=_truncate(evse.tariffs_json),
                    detail=tariff_problem,
                    occurrence_count=occurrence_count,
                )
            )

    return violations


def _tariff_json_problem(tariffs_json: str | None) -> str | None:
    if not tariffs_json:
        return "has_tariff is true but tariffs_json is missing"
    try:
        parsed = json.loads(tariffs_json)
    except ValueError as exc:
        return f"tariffs_json is not valid JSON: {exc}"
    if not isinstance(parsed, list) or not parsed:
        return "tariffs_json must be a non-empty JSON list"
    for item in parsed:
        try:
            entry = DynamicTariffEntry.model_validate(item)
        except ValidationError as exc:
            return f"invalid tariff entry: {exc.errors()[0]['msg']}"
        if len(entry.tariffs) == 0:
            return "tariff entry carries an empty tariffs payload"
    return None
