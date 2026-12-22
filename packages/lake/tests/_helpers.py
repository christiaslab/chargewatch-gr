"""Shared raw archive and real-fixture helpers for packages/lake tests."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "dashboard" / "tests" / "fixtures"


def zip_json(payload: object, *, filename: str = "feed.json", bom: bool = True) -> bytes:
    """Encode a JSON payload as a compressed .json.zip archive."""
    return zip_text(json.dumps(payload), filename=filename, bom=bom)


def zip_text(text: str, *, filename: str = "feed.json", bom: bool = True) -> bytes:
    """Compress text as the only member of a .json.zip archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(filename, text.encode("utf-8-sig" if bom else "utf-8"))
    return buf.getvalue()


def zip_fixture(name: str) -> bytes:
    """Zip one real JSON fixture from dashboard/tests/fixtures/ with UTF-8 BOM."""
    text = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text.encode("utf-8-sig"))
    return buf.getvalue()


def write_raw(raw_root: Path, obj_name: str, payload: bytes) -> None:
    """Write raw bytes under a local RawStore root, creating parent directories."""
    target = raw_root / obj_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
