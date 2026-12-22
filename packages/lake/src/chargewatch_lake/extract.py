"""Pure extraction from raw OCPI .json.zip snapshots into Bronze rows."""

from __future__ import annotations

import io
import json
import math
import zipfile
import zlib
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any

from chargewatch_raw.layout import RawObject

__all__ = [
    "BronzeExtractError",
    "DynamicEvseRow",
    "ExtractResult",
    "StaticEvseRow",
    "StaticLocationRow",
    "extract_dynamic",
    "extract_static",
    "read_raw_document",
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
class StaticLocationRow:
    """One static location record at grain (slot_utc, location_id)."""

    dt: date
    slot_utc: datetime
    source_object: str
    location_id: str
    country_code: str | None
    party_id: str | None
    publish: bool | None
    publish_conflict: bool
    evse_count: int
    city_raw: str | None
    latitude: float | None
    longitude: float | None
    parking_type: str | None
    energy_mix_json: str | None


@dataclass(frozen=True)
class ExtractResult[RowT]:
    """Extracted Bronze rows and data-quality counters for one raw snapshot."""

    raw_object: RawObject
    rows: tuple[RowT, ...]
    duplicate_evse_count: int
    dropped_invalid_key_count: int
    locations: tuple[StaticLocationRow, ...] = ()


@dataclass
class _LocationAccumulator:
    country_code: str | None = None
    party_id: str | None = None
    city_raw: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    parking_type: str | None = None
    energy_mix_json: str | None = None
    saw_publish_true: bool = False
    saw_publish_false: bool = False
    evse_count: int = 0

    def observe(
        self,
        *,
        publish: bool | None,
        country_code: str | None,
        party_id: str | None,
        city_raw: str | None,
        latitude: float | None,
        longitude: float | None,
        parking_type: str | None,
        energy_mix_json: str | None,
    ) -> None:
        if publish is False:
            self.saw_publish_false = True
        elif publish is True:
            self.saw_publish_true = True
        if self.country_code is None and country_code is not None:
            self.country_code = country_code
        if self.party_id is None and party_id is not None:
            self.party_id = party_id
        if self.city_raw is None and city_raw is not None:
            self.city_raw = city_raw
        if self.latitude is None and latitude is not None:
            self.latitude = latitude
        if self.longitude is None and longitude is not None:
            self.longitude = longitude
        if self.parking_type is None and parking_type is not None:
            self.parking_type = parking_type
        if self.energy_mix_json is None and energy_mix_json is not None:
            self.energy_mix_json = energy_mix_json

    @property
    def resolved_publish(self) -> bool | None:
        if self.saw_publish_false:
            return False
        if self.saw_publish_true:
            return True
        return None

    @property
    def publish_conflict(self) -> bool:
        return self.saw_publish_true and self.saw_publish_false


def _key(value: object) -> str:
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
    except (ValueError, OverflowError):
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


def read_raw_document(zip_bytes: bytes) -> dict[str, Any]:
    """Decode one UTF-8-BOM JSON object from a raw .json.zip archive."""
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
    except (ValueError, RecursionError) as exc:
        raise BronzeExtractError("raw archive does not contain valid UTF-8 JSON") from exc
    if not isinstance(document, dict):
        raise BronzeExtractError("raw JSON document is not an object")
    return document


def _read_locations(zip_bytes: bytes) -> list[Any]:
    document = read_raw_document(zip_bytes)
    locations = document.get("Locations")
    if not isinstance(locations, list):
        raise BronzeExtractError("raw JSON document has no 'Locations' list")
    return locations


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
    """Extract static charge-point and location rows for one canonical RawObject.

    Fails closed when no usable location is listed or when no location carries
    a ``publish`` key. Resolves duplicate location_ids with any-false-wins
    publish semantics and never reads ``status`` or ``state``.
    """
    if raw_obj.feed != "static":
        raise ValueError(f"expected feed='static', got {raw_obj.feed!r}")

    dt = raw_obj.slot.date()
    slot_utc = raw_obj.slot
    source_object = raw_obj.name
    seen: set[tuple[str, str]] = set()
    rows: list[StaticEvseRow] = []
    loc_accumulators: dict[str, _LocationAccumulator] = {}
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

        acc = loc_accumulators.setdefault(location_id, _LocationAccumulator())
        acc.observe(
            publish=publish,
            country_code=country_code,
            party_id=party_id,
            city_raw=city_raw,
            latitude=latitude,
            longitude=longitude,
            parking_type=parking_type,
            energy_mix_json=energy_mix_json,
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
            acc.evse_count += 1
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

    if not loc_accumulators:
        raise BronzeExtractError("static file lists no usable locations")
    if not has_publish_key:
        raise BronzeExtractError("no location in the static file carries a 'publish' key")

    resolved_rows = tuple(
        replace(row, publish=loc_accumulators[row.location_id].resolved_publish)
        if row.publish != loc_accumulators[row.location_id].resolved_publish
        else row
        for row in rows
    )
    location_rows = tuple(
        StaticLocationRow(
            dt=dt,
            slot_utc=slot_utc,
            source_object=source_object,
            location_id=loc_id,
            country_code=acc.country_code,
            party_id=acc.party_id,
            publish=acc.resolved_publish,
            publish_conflict=acc.publish_conflict,
            evse_count=acc.evse_count,
            city_raw=acc.city_raw,
            latitude=acc.latitude,
            longitude=acc.longitude,
            parking_type=acc.parking_type,
            energy_mix_json=acc.energy_mix_json,
        )
        for loc_id, acc in loc_accumulators.items()
    )

    return ExtractResult(
        raw_object=raw_obj,
        rows=resolved_rows,
        duplicate_evse_count=duplicate_evse_count,
        dropped_invalid_key_count=dropped_invalid_key_count,
        locations=location_rows,
    )
