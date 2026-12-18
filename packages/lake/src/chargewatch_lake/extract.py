"""Pure extraction from raw OCPI .json.zip snapshots into Bronze charge-point rows.

No network, no GCS, and no DuckDB I/O live here. Every data rule from CLAUDE.md,
GLOSSARY.md, and docs/specs/m2-bronze-lake.md is enforced directly on raw bytes:

- UTF-8 with BOM decoding (utf-8-sig) inside the zip archive.
- Grain is (location_id, evse_uid), never evse_uid alone; first seen wins per file.
- Normalised stripped string/integer ids (excluding bool); invalid ids are dropped
  and counted.
- Static file fails closed if no usable location is present or no location carries
  a 'publish' key. Rows with publish=false are retained in Bronze so downstream
  layers apply the publish filter and count unpublished locations deterministically.
- Never reads 'state' from any location and never reads 'status' from the static file.
"""

from __future__ import annotations

import io
import json
import math
import zipfile
import zlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from chargewatch_raw.layout import RawObject

__all__ = [
    "BronzeExtractError",
    "DynamicEvseRow",
    "ExtractResult",
    "StaticEvseRow",
    "extract_dynamic",
    "extract_static",
]


class BronzeExtractError(ValueError):
    """A raw archive cannot be decoded or fails a fail-closed Bronze invariant."""


@dataclass(frozen=True)
class DynamicEvseRow:
    """One dynamic charge-point observation at grain (slot_utc, location_id, evse_uid)."""

    dt: date
    slot_utc: datetime
    source_object: str
    country_code: str | None
    party_id: str | None
    location_id: str
    evse_uid: str
    evse_id: str | None
    status: str | None
    evse_last_updated_utc: datetime | None
    location_last_updated_utc: datetime | None
    connector_count: int
    has_tariff: bool
    tariffs_json: str | None


@dataclass(frozen=True)
class StaticEvseRow:
    """One static charge-point record at grain (slot_utc, location_id, evse_uid)."""

    dt: date
    slot_utc: datetime
    source_object: str
    country_code: str | None
    party_id: str | None
    location_id: str
    publish: bool | None
    city_raw: str | None
    latitude: float | None
    longitude: float | None
    parking_type: str | None
    energy_mix_json: str | None
    evse_uid: str
    evse_id: str | None
    connector_count: int
    connectors_json: str | None


@dataclass(frozen=True)
class ExtractResult[RowT]:
    """Extracted Bronze rows and data-quality counters for one raw snapshot."""

    raw_object: RawObject
    rows: tuple[RowT, ...]
    duplicate_evse_count: int
    dropped_invalid_key_count: int


def _key(value: object) -> str:
    """Normalise an id to a stripped string; empty string means unusable."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        return ""
    return str(value).strip()


def _clean_text(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, int):
        return str(value)
    return None


def _parse_float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, int | float):
            parsed = float(value)
        elif isinstance(value, str) and value.strip():
            parsed = float(value.strip())
        else:
            return None
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def _parse_publish(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "false":
            return False
        if lowered == "true":
            return True
    return None


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _compact_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _list_of(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _read_locations(zip_bytes: bytes) -> list[Any]:
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            json_members = [m for m in members if m.filename.lower().endswith(".json")]
            chosen = json_members or members
            if not chosen:
                raise BronzeExtractError("raw zip archive is empty")
            raw_bytes = archive.read(chosen[0])
    except zipfile.BadZipFile as exc:
        raise BronzeExtractError("raw payload is not a valid zip archive") from exc
    except (zlib.error, EOFError, OSError, NotImplementedError, RuntimeError) as exc:
        raise BronzeExtractError("raw zip archive is corrupt or unsupported") from exc
    try:
        document = json.loads(raw_bytes.decode("utf-8-sig"))
    except ValueError as exc:
        raise BronzeExtractError("raw archive does not contain valid UTF-8 JSON") from exc
    if not isinstance(document, dict) or not isinstance(document.get("Locations"), list):
        raise BronzeExtractError("raw JSON document has no 'Locations' list")
    return document["Locations"]


def _extract_dynamic_tariffs(connectors: list[Any]) -> tuple[int, bool, str | None]:
    connector_count = 0
    tariff_entries: list[dict[str, Any]] = []
    for connector in connectors:
        if not isinstance(connector, dict):
            continue
        connector_count += 1
        tariffs = connector.get("_openapiTariffs")
        if isinstance(tariffs, list | dict) and len(tariffs) > 0:
            tariff_entries.append(
                {
                    "connector_id": _key(connector.get("id")) or None,
                    "tariffs": tariffs,
                }
            )
    if not tariff_entries:
        return connector_count, False, None
    return connector_count, True, _compact_json(tariff_entries)


def _extract_static_connectors(connectors: list[Any]) -> tuple[int, str | None]:
    specs: list[dict[str, Any]] = []
    for connector in connectors:
        if not isinstance(connector, dict):
            continue
        power_type = _key(connector.get("power_type")).upper() or None
        specs.append(
            {
                "id": _key(connector.get("id")) or None,
                "standard": _clean_text(connector.get("standard")),
                "format": _clean_text(connector.get("format")),
                "power_type": power_type,
                "max_voltage": _parse_float(connector.get("max_voltage")),
                "max_amperage": _parse_float(connector.get("max_amperage")),
                "max_electric_power": _parse_float(connector.get("max_electric_power")),
            }
        )
    if not specs:
        return 0, None
    return len(specs), _compact_json(specs)


def extract_dynamic(raw_obj: RawObject, zip_bytes: bytes) -> ExtractResult[DynamicEvseRow]:
    """Extract dynamic feed charge-point rows for one canonical RawObject."""
    if raw_obj.feed != "dynamic":
        raise ValueError(f"expected feed='dynamic', got {raw_obj.feed!r}")

    dt = raw_obj.slot.date()
    slot_utc = raw_obj.slot
    source_object = raw_obj.name
    seen: set[tuple[str, str]] = set()
    rows: list[DynamicEvseRow] = []
    duplicate_evse_count = 0
    dropped_invalid_key_count = 0

    for location in _read_locations(zip_bytes):
        if not isinstance(location, dict):
            dropped_invalid_key_count += 1
            continue
        location_id = _key(location.get("id"))
        if not location_id:
            dropped_invalid_key_count += 1
            continue
        country_code = _clean_text(location.get("country_code"))
        party_id = _clean_text(location.get("party_id"))
        location_last_updated_utc = _parse_timestamp(location.get("last_updated"))

        for evse in _list_of(location.get("evses")):
            if not isinstance(evse, dict):
                dropped_invalid_key_count += 1
                continue
            evse_uid = _key(evse.get("uid"))
            if not evse_uid:
                dropped_invalid_key_count += 1
                continue
            grain = (location_id, evse_uid)
            if grain in seen:
                duplicate_evse_count += 1
                continue
            seen.add(grain)
            raw_status = evse.get("status")
            status = None if raw_status is None else str(raw_status)
            connector_count, has_tariff, tariffs_json = _extract_dynamic_tariffs(
                _list_of(evse.get("connectors"))
            )
            rows.append(
                DynamicEvseRow(
                    dt=dt,
                    slot_utc=slot_utc,
                    source_object=source_object,
                    country_code=country_code,
                    party_id=party_id,
                    location_id=location_id,
                    evse_uid=evse_uid,
                    evse_id=_clean_text(evse.get("evse_id")),
                    status=status,
                    evse_last_updated_utc=_parse_timestamp(evse.get("last_updated")),
                    location_last_updated_utc=location_last_updated_utc,
                    connector_count=connector_count,
                    has_tariff=has_tariff,
                    tariffs_json=tariffs_json,
                )
            )

    return ExtractResult(
        raw_object=raw_obj,
        rows=tuple(rows),
        duplicate_evse_count=duplicate_evse_count,
        dropped_invalid_key_count=dropped_invalid_key_count,
    )


def extract_static(raw_obj: RawObject, zip_bytes: bytes) -> ExtractResult[StaticEvseRow]:
    """Extract static file charge-point rows for one canonical RawObject.

    Fails closed when no usable location is listed or when no location carries
    a ``publish`` key. Never reads ``status`` or ``state``.
    """
    if raw_obj.feed != "static":
        raise ValueError(f"expected feed='static', got {raw_obj.feed!r}")

    dt = raw_obj.slot.date()
    slot_utc = raw_obj.slot
    source_object = raw_obj.name
    seen: set[tuple[str, str]] = set()
    rows: list[StaticEvseRow] = []
    usable_locations = 0
    has_publish_key = False
    duplicate_evse_count = 0
    dropped_invalid_key_count = 0

    for location in _read_locations(zip_bytes):
        if not isinstance(location, dict):
            dropped_invalid_key_count += 1
            continue
        location_id = _key(location.get("id"))
        if not location_id:
            dropped_invalid_key_count += 1
            continue
        usable_locations += 1
        if "publish" in location:
            has_publish_key = True
        publish = _parse_publish(location.get("publish"))
        country_code = _clean_text(location.get("country_code"))
        party_id = _clean_text(location.get("party_id"))
        city_raw = _clean_text(location.get("city"))
        parking_type = _clean_text(location.get("parking_type"))

        coords = location.get("coordinates")
        latitude = _parse_float(coords.get("latitude")) if isinstance(coords, dict) else None
        longitude = _parse_float(coords.get("longitude")) if isinstance(coords, dict) else None

        energy_mix = location.get("energy_mix")
        energy_mix_json = (
            _compact_json(energy_mix)
            if isinstance(energy_mix, dict | list) and len(energy_mix) > 0
            else None
        )

        for evse in _list_of(location.get("evses")):
            if not isinstance(evse, dict):
                dropped_invalid_key_count += 1
                continue
            evse_uid = _key(evse.get("uid"))
            if not evse_uid:
                dropped_invalid_key_count += 1
                continue
            grain = (location_id, evse_uid)
            if grain in seen:
                duplicate_evse_count += 1
                continue
            seen.add(grain)
            connector_count, connectors_json = _extract_static_connectors(
                _list_of(evse.get("connectors"))
            )
            rows.append(
                StaticEvseRow(
                    dt=dt,
                    slot_utc=slot_utc,
                    source_object=source_object,
                    country_code=country_code,
                    party_id=party_id,
                    location_id=location_id,
                    publish=publish,
                    city_raw=city_raw,
                    latitude=latitude,
                    longitude=longitude,
                    parking_type=parking_type,
                    energy_mix_json=energy_mix_json,
                    evse_uid=evse_uid,
                    evse_id=_clean_text(evse.get("evse_id")),
                    connector_count=connector_count,
                    connectors_json=connectors_json,
                )
            )

    if usable_locations == 0:
        raise BronzeExtractError("static file lists no usable locations")
    if not has_publish_key:
        raise BronzeExtractError("no location in the static file carries a 'publish' key")

    return ExtractResult(
        raw_object=raw_obj,
        rows=tuple(rows),
        duplicate_evse_count=duplicate_evse_count,
        dropped_invalid_key_count=dropped_invalid_key_count,
    )
