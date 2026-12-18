"""Unit tests for Tier 1 raw envelopes and Tier 2 Pydantic entity contracts."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from chargewatch_lake.contracts import (
    OCPI_STATUS_VALUES,
    ContractViolationError,
    check_dynamic_evse,
    check_static_evse,
    check_static_location,
    validate_raw_envelope,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "dashboard" / "tests" / "fixtures"


def _zip_json(payload: object) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("feed.json", json.dumps(payload).encode("utf-8-sig"))
    return buf.getvalue()


def _zip_fixture(name: str) -> bytes:
    text = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text.encode("utf-8-sig"))
    return buf.getvalue()


def test_real_fixture_raw_envelopes_pass():
    validate_raw_envelope("static", _zip_fixture("static.json"))
    validate_raw_envelope("dynamic", _zip_fixture("dynamic.json"))


@pytest.mark.parametrize(
    ("feed", "payload", "match"),
    [
        ("static", {"status": "ok"}, "schema drift"),
        ("dynamic", {"Locations": "not-a-list"}, "schema drift"),
        ("static", {"Locations": []}, "empty 'Locations'"),
        ("static", {"Locations": [{"id": "L1", "evses": []}]}, "carrying 'publish'"),
        ("dynamic", {"Locations": [{"id": "  ", "evses": []}]}, "usable 'id'"),
        ("dynamic", {"Locations": [{"id": "L1", "charge_points": []}]}, "'evses' list"),
        (
            "static",
            {"Locations": [{"id": "L1", "publish": True, "evses": [{"id": "E1"}]}]},
            "'uid'",
        ),
        (
            "dynamic",
            {"Locations": [{"id": "L1", "evses": [{"uid": "E1", "connectors": []}]}]},
            "carrying 'status'",
        ),
    ],
)
def test_raw_envelope_fails_closed_on_structural_drift(feed, payload, match):
    with pytest.raises(ContractViolationError, match=match):
        validate_raw_envelope(feed, _zip_json(payload))


def test_raw_envelope_fails_closed_on_bad_zip():
    with pytest.raises(ContractViolationError, match="unreadable"):
        validate_raw_envelope("dynamic", b"not-a-zip")


def test_static_location_contract_rules():
    clean = check_static_location(
        {
            "location_id": "L1",
            "party_id": "PPC",
            "publish": True,
            "publish_conflict": False,
            "latitude": 37.9838,
            "longitude": 23.7275,
        }
    )
    assert clean == []

    no_coords = check_static_location({"location_id": "L2", "publish": True})
    assert no_coords == []

    conflict = check_static_location(
        {
            "location_id": "L3",
            "party_id": "NRG",
            "publish": False,
            "publish_conflict": True,
            "latitude": 37.98,
            "longitude": None,
        }
    )
    assert {v.rule for v in conflict} == {"publish_conflict", "incomplete_coords"}

    outside = check_static_location(
        {
            "location_id": "L4",
            "latitude": 52.52,
            "longitude": 13.40,
        }
    )
    assert [v.rule for v in outside] == ["coords_out_of_greece"]


def test_static_evse_contract_rules():
    valid_connectors = json.dumps(
        [
            {
                "id": "1",
                "power_type": "DC",
                "max_voltage": 400.0,
                "max_amperage": 125.0,
                "max_electric_power": 50000.0,
            }
        ]
    )
    assert (
        check_static_evse(
            {
                "location_id": "L1",
                "evse_uid": "E1",
                "connector_count": 1,
                "connectors_json": valid_connectors,
            }
        )
        == []
    )

    bad_json = check_static_evse(
        {
            "location_id": "L1",
            "evse_uid": "E1",
            "connector_count": 1,
            "connectors_json": "{broken",
        }
    )
    assert [v.rule for v in bad_json] == ["invalid_connectors_json"]

    bad_fields = check_static_evse(
        {
            "location_id": "L1",
            "evse_uid": "E2",
            "connector_count": 1,
            "connectors_json": json.dumps(
                [
                    {
                        "id": "1",
                        "power_type": "NUCLEAR",
                        "max_voltage": -10.0,
                        "max_electric_power": -5.0,
                    }
                ]
            ),
        }
    )
    assert [v.rule for v in bad_fields] == [
        "invalid_power_type",
        "negative_connector_rating",
        "negative_connector_rating",
    ]


def test_dynamic_evse_contract_rules():
    for status in OCPI_STATUS_VALUES:
        assert (
            check_dynamic_evse(
                {
                    "location_id": "L1",
                    "evse_uid": "E1",
                    "status": status,
                    "connector_count": 1,
                    "has_tariff": False,
                    "tariffs_json": None,
                }
            )
            == []
        )

    missing = check_dynamic_evse(
        {
            "location_id": "L1",
            "evse_uid": "E1",
            "status": "  ",
            "connector_count": -1,
            "has_tariff": True,
            "tariffs_json": None,
        },
        occurrence_count=12,
    )
    assert {v.rule for v in missing} == {
        "missing_status",
        "negative_connector_count",
        "invalid_tariffs_json",
    }
    assert all(v.occurrence_count == 12 for v in missing)

    unknown = check_dynamic_evse(
        {
            "location_id": "L1",
            "evse_uid": "E2",
            "status": "BROKEN_CUSTOM",
            "connector_count": 1,
            "has_tariff": True,
            "tariffs_json": json.dumps([{"connector_id": "1", "tariffs": []}]),
        }
    )
    assert [v.rule for v in unknown] == ["unknown_status", "invalid_tariffs_json"]
