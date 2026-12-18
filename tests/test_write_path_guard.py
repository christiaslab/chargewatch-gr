"""The ingestion write path reaches nothing but GCS.

CLAUDE.md hard rule and docs/specs/m1-logger.md section 4: the logger fetches bytes and stores
bytes; no Neon, no DuckLake, no validation before the write. Contracts live downstream of raw.
These tests make that rule fail loudly the moment a lake or warehouse driver enters the package.
"""

import ast
import re
import shlex
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
RAW_LAYOUT_PYPROJECT = ROOT / "packages" / "raw-layout" / "pyproject.toml"
RAW_LAYOUT_SRC = ROOT / "packages" / "raw-layout" / "src" / "chargewatch_raw"
SRC = ROOT / "src" / "chargewatch"

ALLOWED_RUNTIME = {
    "chargewatch-raw-layout",
    "fastapi",
    "uvicorn",
    "httpx",
    "google-cloud-storage",
    "pydantic-settings",
}
ALLOWED_DEV = {"pytest", "ruff"}
FORBIDDEN_WORDS = (
    "neon",
    "duckdb",
    "psycopg",
    "polars",
    "ducklake",
    "sqlmesh",
    "chargewatch_lake",
    "pyarrow",
    "gcsfs",
)
FORBIDDEN_MODULES = {
    "asyncpg",
    "chargewatch_lake",
    "duckdb",
    "ducklake",
    "gcsfs",
    "polars",
    "psycopg",
    "psycopg2",
    "pyarrow",
    "sqlalchemy",
    "sqlmesh",
}


def _name(requirement: str) -> str:
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].strip().lower()


def _pyproject() -> dict:
    with PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)


def _top_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def test_runtime_dependencies_are_exactly_the_allowed_set():
    declared = {_name(dep) for dep in _pyproject()["project"]["dependencies"]}
    assert declared == ALLOWED_RUNTIME

    raw_pyproject = tomllib.loads(RAW_LAYOUT_PYPROJECT.read_text(encoding="utf-8"))
    assert raw_pyproject["project"]["dependencies"] == []


def test_dev_dependencies_are_exactly_pytest_and_ruff():
    declared = {_name(dep) for dep in _pyproject()["dependency-groups"]["dev"]}
    assert declared == ALLOWED_DEV


def test_pyproject_names_no_lake_or_warehouse_driver():
    text = PYPROJECT.read_text(encoding="utf-8").lower()
    present = [word for word in FORBIDDEN_WORDS if word in text]
    assert present == []


def test_no_module_under_src_imports_a_lake_or_warehouse_driver():
    modules = sorted(SRC.rglob("*.py"))
    assert modules, "no modules found under src/chargewatch"
    offenders = {
        str(path.relative_to(ROOT)): sorted(_top_level_imports(path) & FORBIDDEN_MODULES)
        for path in modules
    }
    offenders = {path: names for path, names in offenders.items() if names}
    assert offenders == {}


def test_dockerfile_installs_only_the_logger_package():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    sync_lines = [line.strip() for line in dockerfile.splitlines() if "uv sync" in line]
    assert sync_lines, "Dockerfile has no uv sync step"
    for line in sync_lines:
        tokens = shlex.split(line)
        assert "--all-packages" not in tokens, line
        assert not any("chargewatch-lake" in tok for tok in tokens), line
        pkg_values = [
            tokens[i + 1] if i + 1 < len(tokens) else ""
            for i, tok in enumerate(tokens)
            if tok == "--package"
        ]
        assert pkg_values == ["chargewatch"], line
        assert not any(tok.startswith("--package=") for tok in tokens), line
    assert "packages/lake/src" not in dockerfile

    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    lines = [line.strip() for line in dockerignore.splitlines() if line.strip()]
    assert "*" in lines
    negations = {line for line in lines if line.startswith("!")}
    allowed_negations = {
        "!pyproject.toml",
        "!uv.lock",
        "!packages/raw-layout/",
        "!packages/lake/pyproject.toml",
        "!src/",
    }
    assert negations <= allowed_negations, negations - allowed_negations


def test_dockerfile_lake_installs_only_lake_and_excludes_logger():
    dockerfile = (ROOT / "Dockerfile.lake").read_text(encoding="utf-8")
    sync_lines = [line.strip() for line in dockerfile.splitlines() if "uv sync" in line]
    assert sync_lines, "Dockerfile.lake has no uv sync step"
    for line in sync_lines:
        tokens = shlex.split(line)
        assert "--all-packages" not in tokens, line
        pkg_values = [
            tokens[i + 1] if i + 1 < len(tokens) else ""
            for i, tok in enumerate(tokens)
            if tok == "--package"
        ]
        assert pkg_values == ["chargewatch-lake"], line
        assert not any(tok.startswith("--package=") for tok in tokens), line
    for line in dockerfile.splitlines():
        stripped = line.strip()
        if not stripped.startswith("COPY "):
            continue
        tokens = shlex.split(stripped)[1:]
        sources = [tok for tok in tokens[:-1] if not tok.startswith("--")]
        for src in sources:
            cleaned = src.removeprefix("./").rstrip("/")
            assert cleaned not in {"", ".", "src", "dashboard"}, line
            assert not cleaned.startswith(("src/", "dashboard/")), line
    assert "USER app" in dockerfile
    assert "INSTALL ducklake" in dockerfile
    assert "INSTALL postgres" in dockerfile

    lake_ignore = (ROOT / "Dockerfile.lake.dockerignore").read_text(encoding="utf-8")
    lines = [line.strip() for line in lake_ignore.splitlines() if line.strip()]
    assert "*" in lines
    negations = {line for line in lines if line.startswith("!")}
    allowed_lake_negations = {
        "!pyproject.toml",
        "!uv.lock",
        "!packages/raw-layout/",
        "!packages/lake/pyproject.toml",
        "!packages/lake/src/",
    }
    assert negations <= allowed_lake_negations, negations - allowed_lake_negations


def test_raw_layout_uses_stdlib_only():
    modules = sorted(RAW_LAYOUT_SRC.rglob("*.py"))
    assert modules, "no modules found under packages/raw-layout/src/chargewatch_raw"
    for path in modules:
        imports = _top_level_imports(path)
        allowed = (
            sys.stdlib_module_names
            if path.name == "layout.py"
            else (sys.stdlib_module_names | {"chargewatch_raw"})
        )
        assert imports <= allowed, f"{path.name}: {imports - allowed}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        relative_imports = [
            node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level > 0
        ]
        assert relative_imports == [], path.name

    reexport_path = SRC / "raw" / "layout.py"
    assert _top_level_imports(reexport_path) == {"chargewatch_raw"}

    from chargewatch.raw import layout as logger_raw_layout
    from chargewatch_raw import layout as shared_raw_layout

    assert logger_raw_layout.RawObject is shared_raw_layout.RawObject
    assert logger_raw_layout.object_name is shared_raw_layout.object_name
