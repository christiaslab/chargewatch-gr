import ast
from datetime import UTC, datetime
from pathlib import Path

import chargewatch_lake
from chargewatch.raw.layout import RawObject, iter_raw_objects, listing_prefix


def test_lake_package_reexports_raw_layout_helpers():
    assert chargewatch_lake.RawObject is RawObject
    assert chargewatch_lake.iter_raw_objects is iter_raw_objects
    assert chargewatch_lake.listing_prefix is listing_prefix


def test_lake_package_round_trips_raw_object_without_touching_logger():
    sample = "raw/dynamic/dt=2026-09-22/20260922T1040Z.json.zip"
    parsed = list(
        chargewatch_lake.iter_raw_objects(
            [
                "raw/smoke/GR.IDRO.dynamic.data.latest.json.zip",
                sample,
            ]
        )
    )
    assert parsed == [
        chargewatch_lake.RawObject(
            feed="dynamic",
            slot=datetime(2026, 9, 22, 10, 40, tzinfo=UTC),
        )
    ]
    assert parsed[0].name == sample
    assert chargewatch_lake.listing_prefix("dynamic") == "raw/dynamic/"

    tree = ast.parse(Path(chargewatch_lake.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert not any(mod.startswith("chargewatch.logger") for mod in imported)
