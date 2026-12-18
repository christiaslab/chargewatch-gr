import ast
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import chargewatch_lake
from chargewatch_raw.layout import RawObject, iter_raw_objects, listing_prefix

LAKE_ROOT = Path(__file__).resolve().parents[1]
LAKE_SRC = LAKE_ROOT / "src" / "chargewatch_lake"
FORBIDDEN_LAKE_DEPS = {"chargewatch", "fastapi", "uvicorn", "httpx"}


def _dep_name(requirement: str) -> str:
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].strip().lower()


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


def test_lake_package_excludes_logger_package_and_web_dependencies():
    pyproject = tomllib.loads((LAKE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = {_dep_name(dep) for dep in pyproject["project"]["dependencies"]}
    assert "chargewatch-raw-layout" in declared
    assert not (declared & FORBIDDEN_LAKE_DEPS), declared & FORBIDDEN_LAKE_DEPS

    for path in sorted(LAKE_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
        assert not any(
            mod == "chargewatch" or mod.startswith("chargewatch.") for mod in imported
        ), f"{path.name} imports {imported}"
