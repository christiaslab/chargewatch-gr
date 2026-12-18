"""Tests for pure Bronze extraction rules over synthetic and real-fixture feeds."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from chargewatch_lake.extract import (
    BronzeExtractError,
    extract_dynamic,
    extract_static,
)
from chargewatch_raw.layout import RawObject

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "dashboard" / "tests" / "fixtures"
SLOT = datetime(2026, 12, 6, 6, 0, tzinfo=UTC)


def _zip_json(payload: object, *, filename: str = "data.json", bom: bool = True) -> bytes:
    raw = json.dumps(payload).encode("utf-8-sig" if bom else "utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(filename, raw)
    return buf.getvalue()


def _zip_fixture(name: str) -> bytes:
    text = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text.encode("utf-8-sig"))
    return buf.getvalue()


def test_real_fixture_dynamic_extraction_preserves_tariffs_and_orphans():
    raw_obj = RawObject(feed="dynamic", slot=SLOT)
    result = extract_dynamic(raw_obj, _zip_fixture("dynamic.json"))

    assert result.rows
    assert result.duplicate_evse_count == 0
    assert result.dropped_invalid_key_count == 0

    operators = {row.party_id for row in result.rows}
    assert {"PPC", "NRG", "LDL", "JLT", "WAV"} <= operators

    # Dynamic-only location in the trimmed fixture is preserved in Bronze for M3 quarantine.
    orphan_rows = [r for r in result.rows if r.location_id == "GR-LDL-S38393180"]
    assert orphan_rows

    # Known tariffed PPC location from fixtures/SOURCE.md.
    tariff_rows = [r for r in result.rows if r.location_id == "GR-PPC-Scs32679-L"]
    assert tariff_rows
    assert any(r.has_tariff and r.tariffs_json is not None for r in tariff_rows)
    for row in tariff_rows:
        if row.has_tariff:
            parsed = json.loads(row.tariffs_json)
            assert isinstance(parsed, list) and len(parsed) > 0

    # Shared uid across multiple locations stays separate at (location_id, evse_uid) grain.
    shared_uid_rows = [r for r in result.rows if r.evse_uid == "GR-PPC-E0000001996-2"]
    assert len({r.location_id for r in shared_uid_rows}) >= 2


def test_real_fixture_static_extraction_retains_publish_flag_and_power_types():
    raw_obj = RawObject(feed="static", slot=datetime(2026, 12, 6, 3, 0, tzinfo=UTC))
    result = extract_static(raw_obj, _zip_fixture("static.json"))

    assert result.rows
    assert result.duplicate_evse_count == 0
    assert result.dropped_invalid_key_count == 0

    unpublished_ids = {r.location_id for r in result.rows if r.publish is False}
    assert {"GR-PPC-Scs32624-L", "GR-NRG-S16"} == unpublished_ids

    published_rows = [r for r in result.rows if r.publish is True]
    assert published_rows

    power_types = set()
    for row in result.rows:
        assert not hasattr(row, "status")
        if row.connectors_json:
            for conn in json.loads(row.connectors_json):
                if conn["power_type"] is not None:
                    power_types.add(conn["power_type"])
    assert {"AC_3_PHASE", "DC"} <= power_types


def test_dynamic_grain_deduplication_and_key_normalisation():
    raw_obj = RawObject(feed="dynamic", slot=SLOT)
    payload = {
        "Locations": [
            "not-a-dict",
            {"id": True, "evses": [{"uid": "U1"}]},
            {"id": "   ", "evses": [{"uid": "U1"}]},
            {
                "id": "  LOC-1 ",
                "country_code": "GR",
                "party_id": "PPC",
                "last_updated": "2026-12-06T05:55:00+02:00",
                "evses": [
                    "bad-evse",
                    {"uid": None, "status": "AVAILABLE"},
                    {"uid": False, "status": "AVAILABLE"},
                    {
                        "uid": " EVSE-1 ",
                        "status": "AVAILABLE",
                        "last_updated": "2026-12-06T05:50:00",
                        "connectors": [{"id": 10}],
                    },
                    {
                        "uid": "EVSE-1",
                        "status": "OUTOFORDER",
                        "last_updated": "2026-12-06T05:59:00",
                        "connectors": [{"id": 10}],
                    },
                ],
            },
            {
                "id": 200,
                "country_code": "GR",
                "party_id": "NRG",
                "evses": [
                    {
                        "uid": "EVSE-1",
                        "status": "CHARGING",
                        "last_updated": "0001-01-01T00:30:00+01:00",
                        "connectors": [],
                    }
                ],
            },
        ]
    }
    result = extract_dynamic(raw_obj, _zip_json(payload))

    assert result.duplicate_evse_count == 1
    assert result.dropped_invalid_key_count == 6
    assert len(result.rows) == 2

    first, second = result.rows
    assert (first.location_id, first.evse_uid) == ("LOC-1", "EVSE-1")
    assert first.status == "AVAILABLE"  # first seen wins
    assert first.location_last_updated_utc == datetime(2026, 12, 6, 3, 55, tzinfo=UTC)
    assert first.evse_last_updated_utc == datetime(2026, 12, 6, 5, 50, tzinfo=UTC)
    assert first.connector_count == 1
    assert first.has_tariff is False
    assert first.tariffs_json is None

    assert (second.location_id, second.evse_uid) == ("200", "EVSE-1")
    assert second.status == "CHARGING"
    assert second.evse_last_updated_utc is None  # overflow timestamp becomes None


def test_static_fails_closed_without_publish_key_or_usable_locations():
    raw_obj = RawObject(feed="static", slot=datetime(2026, 12, 6, 3, 0, tzinfo=UTC))

    no_publish = {
        "Locations": [
            {"id": "LOC-1", "evses": [{"uid": "E1", "connectors": []}]},
        ]
    }
    with pytest.raises(BronzeExtractError, match="publish"):
        extract_static(raw_obj, _zip_json(no_publish))

    no_locations = {"Locations": [{"id": "  ", "publish": True}]}
    with pytest.raises(BronzeExtractError, match="usable locations"):
        extract_static(raw_obj, _zip_json(no_locations))


def test_static_extracts_physical_fields_and_ignores_static_status():
    raw_obj = RawObject(feed="static", slot=datetime(2026, 12, 6, 3, 0, tzinfo=UTC))
    payload = {
        "Locations": [
            {
                "id": "LOC-1",
                "country_code": "GR",
                "party_id": "PPC",
                "publish": "false",
                "city": "Αθήνα",
                "coordinates": {"latitude": "37.9838", "longitude": 23.7275},
                "parking_type": "ON_STREET",
                "energy_mix": {"is_green_energy": True},
                "evses": [
                    {
                        "uid": "E1",
                        "evse_id": "GR*PPC*E1",
                        "status": "OUTOFORDER",
                        "connectors": [
                            {
                                "id": " 1 ",
                                "standard": "IEC_62196_T2",
                                "format": "SOCKET",
                                "power_type": " dc ",
                                "max_voltage": 400,
                                "max_amperage": "125",
                                "max_electric_power": 50000,
                            }
                        ],
                    }
                ],
            }
        ]
    }
    result = extract_static(raw_obj, _zip_json(payload))
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.publish is False
    assert row.city_raw == "Αθήνα"
    assert row.latitude == pytest.approx(37.9838)
    assert row.longitude == pytest.approx(23.7275)
    assert row.parking_type == "ON_STREET"
    assert json.loads(row.energy_mix_json) == {"is_green_energy": True}
    assert row.connector_count == 1
    specs = json.loads(row.connectors_json)
    assert specs == [
        {
            "id": "1",
            "standard": "IEC_62196_T2",
            "format": "SOCKET",
            "power_type": "DC",
            "max_voltage": 400.0,
            "max_amperage": 125.0,
            "max_electric_power": 50000.0,
        }
    ]


@pytest.mark.parametrize(
    "bad_bytes",
    [
        b"not a zip at all",
        _zip_json({"status": "ok"}),  # missing Locations
    ],
)
def test_corrupt_or_invalid_archives_raise_bronze_extract_error(bad_bytes):
    raw_obj = RawObject(feed="dynamic", slot=SLOT)
    with pytest.raises(BronzeExtractError):
        extract_dynamic(raw_obj, bad_bytes)


def test_empty_zip_and_bad_json_raise_bronze_extract_error():
    raw_obj = RawObject(feed="dynamic", slot=SLOT)

    empty_buf = io.BytesIO()
    with zipfile.ZipFile(empty_buf, "w"):
        pass
    with pytest.raises(BronzeExtractError, match="empty"):
        extract_dynamic(raw_obj, empty_buf.getvalue())

    bad_json_buf = io.BytesIO()
    with zipfile.ZipFile(bad_json_buf, "w") as archive:
        archive.writestr("bad.json", b"{not valid json")
    with pytest.raises(BronzeExtractError, match="UTF-8 JSON"):
        extract_dynamic(raw_obj, bad_json_buf.getvalue())


def test_feed_mismatch_raises_value_error():
    dyn_obj = RawObject(feed="dynamic", slot=SLOT)
    sta_obj = RawObject(feed="static", slot=SLOT)
    with pytest.raises(ValueError, match="dynamic"):
        extract_dynamic(sta_obj, b"")
    with pytest.raises(ValueError, match="static"):
        extract_static(dyn_obj, b"")


def test_static_locations_preserve_zero_evse_and_resolve_publish_conflicts():
    raw_obj = RawObject(feed="static", slot=datetime(2026, 12, 6, 3, 0, tzinfo=UTC))
    payload = {
        "Locations": [
            {
                "id": "LOC-ZERO",
                "party_id": "PPC",
                "publish": False,
                "evses": [],
            },
            {
                "id": "LOC-CONFLICT",
                "party_id": "NRG",
                "publish": True,
                "evses": [{"uid": "E1", "connectors": []}],
            },
            {
                "id": "LOC-CONFLICT",
                "party_id": "NRG",
                "publish": "false",
                "evses": [{"uid": "E1", "connectors": []}, {"uid": "E2", "connectors": []}],
            },
        ]
    }
    result = extract_static(raw_obj, _zip_json(payload))

    by_loc = {loc.location_id: loc for loc in result.locations}
    assert set(by_loc) == {"LOC-ZERO", "LOC-CONFLICT"}
    assert by_loc["LOC-ZERO"].publish is False
    assert by_loc["LOC-ZERO"].publish_conflict is False
    assert by_loc["LOC-ZERO"].evse_count == 0

    assert by_loc["LOC-CONFLICT"].publish is False
    assert by_loc["LOC-CONFLICT"].publish_conflict is True
    assert by_loc["LOC-CONFLICT"].evse_count == 2
    assert all(r.publish is False for r in result.rows if r.location_id == "LOC-CONFLICT")
    assert result.duplicate_evse_count == 1
