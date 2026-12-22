import ast
import re
import tomllib
from pathlib import Path

LAKE_ROOT = Path(__file__).resolve().parents[1]
LAKE_SRC = LAKE_ROOT / "src" / "chargewatch_lake"
FORBIDDEN_LAKE_DEPS = {"chargewatch", "fastapi", "uvicorn", "httpx"}


def _dep_name(requirement: str) -> str:
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].strip().lower()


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
