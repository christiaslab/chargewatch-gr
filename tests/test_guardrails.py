"""Project rules that used to live only as prose in AGENTS.md, now checked.

Each test names the rule it holds. Reasons stay in docs/decisions.md.
"""

import ast
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _tracked(*patterns: str) -> list[Path]:
    names = subprocess.run(
        ["git", "ls-files", "--", *patterns], capture_output=True, text=True, check=True, cwd=ROOT
    ).stdout.split()
    return [ROOT / name for name in names]


def _requirements(pyproject: Path) -> set[str]:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    entries = list(data.get("project", {}).get("dependencies", []))
    for group in data.get("dependency-groups", {}).values():
        entries.extend(item for item in group if isinstance(item, str))
    return {re.split(r"[<>=!~\[; ]", entry, maxsplit=1)[0].strip().lower() for entry in entries}


def _normalize_requirement(spec: str) -> str:
    return re.sub(r"\s+", "", spec.split("#", 1)[0]).lower()


def _requirements_txt(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [line for raw in text.splitlines() if (line := _normalize_requirement(raw))]


def _non_test_code(*patterns: str) -> list[Path]:
    found = [p for p in _tracked(*patterns) if "tests" not in p.relative_to(ROOT).parts]
    assert found, f"no non-test files matched {patterns}"
    return found


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


# Pin exact model versions; never a -latest alias (decision 9).
def test_every_model_is_pinned_to_an_exact_version():
    text = (ROOT / "models.yaml").read_text(encoding="utf-8")
    models = re.findall(r"^\s*model:\s*['\"]?([^\s'\"#]+)", text, re.MULTILINE)
    assert models, "models.yaml names no model"
    for model in models:
        assert "latest" not in model.lower(), model
        assert re.search(r"\d", model), f"{model} names no version"


# No Kafka, Kubernetes, vector database or fine-tuning stack (decision 11).
FORBIDDEN_PACKAGES = {
    "aiokafka", "chromadb", "confluent-kafka", "faiss-cpu", "faiss-gpu", "kafka-python",
    "kubernetes", "lancedb", "pgvector", "pinecone", "pinecone-client", "pymilvus",
    "qdrant-client", "weaviate-client",
}  # fmt: skip


@pytest.mark.parametrize(
    "pyproject",
    [
        "pyproject.toml",
        "dashboard/pyproject.toml",
        "packages/lake/pyproject.toml",
        "packages/raw-layout/pyproject.toml",
    ],
)
def test_no_excluded_stack_dependency(pyproject):
    assert not _requirements(ROOT / pyproject) & FORBIDDEN_PACKAGES


def test_no_kubernetes_manifest():
    for path in _tracked("*.yaml", "*.yml"):
        manifest = re.search(r"^kind:\s*(Deployment|StatefulSet|Pod)\b", path.read_text(), re.M)
        assert not manifest, path


# The dashboard is read-only and stays out of the ingestion path (decision 15).
DASHBOARD_FORBIDDEN = ("chargewatch", "google.cloud", "duckdb", "psycopg", "sqlalchemy", "polars")


@pytest.mark.parametrize("path", _tracked("dashboard/*.py"), ids=lambda p: p.name)
def test_dashboard_imports_no_ingestion_or_warehouse_module(path):
    bad = {name for name in _imports(path) if name.startswith(DASHBOARD_FORBIDDEN)}
    assert not bad, f"{path.name} imports {bad}"


# Keep dashboard/requirements.txt aligned with dashboard/pyproject.toml runtime dependencies.
def test_dashboard_requirements_match_pyproject_runtime_dependencies():
    data = tomllib.loads((ROOT / "dashboard/pyproject.toml").read_text(encoding="utf-8"))
    runtime = sorted(_normalize_requirement(entry) for entry in data["project"]["dependencies"])
    req_lines = _requirements_txt(ROOT / "dashboard/requirements.txt")
    assert runtime
    assert len(req_lines) == len(set(req_lines)), "duplicate entry in dashboard/requirements.txt"
    assert sorted(req_lines) == runtime


# `state` holds junk such as "Good state"; never read it as a region (docs/data-notes.md).
def _reads_state(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            if node.slice.value == "state":
                return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "get" and node.args and isinstance(node.args[0], ast.Constant):
                if node.args[0].value == "state":
                    return True
    return False


@pytest.mark.parametrize(
    "path",
    _non_test_code("src/*.py", "dashboard/*.py", "packages/*/src/*.py"),
    ids=lambda p: str(p.relative_to(ROOT)),
)
def test_no_code_reads_the_state_field(path):
    assert not _reads_state(ast.parse(path.read_text(encoding="utf-8")))


def test_state_detector_catches_both_forms():
    assert _reads_state(ast.parse("x['state']"))
    assert _reads_state(ast.parse("x.get('state', '')"))
    assert not _reads_state(ast.parse("x.get('status')"))
