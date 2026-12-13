"""Shared builders and constants for the dashboard tests, imported as ``feeds``.

Two kinds of input: a small synthetic feed pair built in memory (a zip holding one UTF-8
with BOM JSON file, as served), and the trimmed real fixture under ``fixtures/``
(see ``fixtures/SOURCE.md``), which each test zips in memory. No test touches the network.
"""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from measures import OperatorMeasures

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)  # the synthetic feed's clock
REAL_NOW = datetime(2026, 12, 6, 6, 8, 10, tzinfo=UTC)  # real capture time, from SOURCE.md


def iso(delta: timedelta) -> str:
    return (NOW - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def evse(uid: str, last_updated: str | None, status: str | None = "AVAILABLE") -> dict:
    record: dict = {"uid": uid}
    if status is not None:
        record["status"] = status
    if last_updated is not None:
        record["last_updated"] = last_updated
    return record


def zip_document(document: dict, name: str = "feed.json") -> bytes:
    """One BOM-prefixed JSON file inside a zip, as the registry serves both feeds."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, json.dumps(document).encode("utf-8-sig"))
    return buffer.getvalue()


def dynamic_document() -> dict:
    return {
        "Locations": [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [
                    evse("PPC-1", iso(timedelta(hours=1))),
                    evse("PPC-1", iso(timedelta(hours=1))),  # same pair twice: counted once
                    evse("PPC-2", iso(timedelta(days=1))),  # exactly 24 h: not stale
                    evse("PPC-3", iso(timedelta(days=1, seconds=1))),  # just past: stale
                    evse("PPC-4", None),  # missing last_updated: unknown
                    evse("PPC-5", "Good state"),  # unparseable: unknown
                ],
            },
            {
                "id": "NRG-L1",
                "party_id": "NRG",
                "evses": [
                    evse("GR-SHARED-1", iso(timedelta(days=2))),  # zombie record: stale
                    evse("NRG-2", iso(timedelta(hours=2))),
                ],
            },
            {
                "id": "NRG-L2",
                "party_id": "NRG",
                "evses": [
                    evse("GR-SHARED-1", iso(timedelta(minutes=10))),  # same uid, live record
                    evse("NRG-3", iso(timedelta(days=30))),
                ],
            },
            {
                "id": "BLK-L1",
                "party_id": "BLK",
                "evses": [evse("BLK-1", iso(timedelta(days=366)))],
            },
        ],
        "status": "ok",
        "statusDesc": "success",
    }


def static_locations() -> list[dict]:
    """Static-file locations for the dynamic document above: BLK-L1 is the unpublished one."""
    return [
        {"id": "PPC-L1", "publish": True, "status": "Operational"},
        {"id": "NRG-L1", "publish": True},
        {"id": "NRG-L2", "publish": True},
        {"id": "BLK-L1", "publish": False},
        {"id": "ONLY-IN-STATIC", "publish": True},
    ]


def dynamic_zip(document: dict | None = None) -> bytes:
    return zip_document(document or dynamic_document(), "GR.IDRO.dynamic.data.latest.json")


def static_zip(locations: list[dict] | None = None) -> bytes:
    """The static file's shape: a zip holding one BOM JSON with a top-level 'Locations'."""
    chosen = static_locations() if locations is None else locations
    return zip_document({"Locations": chosen}, "GR.IDRO.static.data.latest.json")


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def real_dynamic_zip(document: dict | None = None) -> bytes:
    return zip_document(
        document or load_fixture("dynamic.json"), "GR.IDRO.dynamic.data.latest.json"
    )


def real_static_zip(document: dict | None = None) -> bytes:
    return zip_document(document or load_fixture("static.json"), "GR.IDRO.static.data.latest.json")


def operator_row(
    operator: str,
    charge_points: int,
    stale: int = 0,
    unknown: int = 0,
    *,
    median_age_hours: float | None = None,
    p90_age_hours: float | None = None,
    distinct_timestamps: int = 0,
    connectors: int = 0,
    tariffed_connectors: int = 0,
    duplicate_uids: int = 0,
    conflicting_uids: int = 0,
    dc_connectors: int = 0,
    unmatched_connectors: int = 0,
) -> "OperatorMeasures":
    """A measures row with defaults for optional fields, for tests of ordering and display."""
    from measures import OperatorMeasures  # not at module level: data-rule tests import feeds

    return OperatorMeasures(
        operator=operator,
        charge_points=charge_points,
        stale=stale,
        unknown=unknown,
        median_age_hours=median_age_hours,
        p90_age_hours=p90_age_hours,
        distinct_timestamps=distinct_timestamps,
        connectors=connectors,
        tariffed_connectors=tariffed_connectors,
        duplicate_uids=duplicate_uids,
        conflicting_uids=conflicting_uids,
        dc_connectors=dc_connectors,
        unmatched_connectors=unmatched_connectors,
    )
