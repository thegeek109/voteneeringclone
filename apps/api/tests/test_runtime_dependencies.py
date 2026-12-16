"""Every package the app imports must be a runtime dependency.

The image installs only [project].dependencies (uv sync --no-dev). A module
imported by app/ but listed only under the dev group works in tests and
crashes the deploy at import (it happened with httpx on 2 Dec 2026)."""

import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

API = Path(__file__).resolve().parents[1]

# Imported directly but installed by a declared package, which pins them.
COMES_WITH = {
    "botocore": "boto3",
    "pydantic": "fastapi",
    "starlette": "fastapi",
}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared() -> set[str]:
    data = tomllib.loads((API / "pyproject.toml").read_text(encoding="utf-8"))
    return {_norm(re.split(r"[<>=!~\[; ]", dep, maxsplit=1)[0]) for dep in data["project"]["dependencies"]}


def _imported_top_levels() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in (API / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                found.setdefault(name.split(".")[0], str(path.relative_to(API)))
    return found


def test_every_imported_package_is_a_runtime_dependency():
    declared = _declared()
    dists = packages_distributions()
    missing = []
    for top, where in sorted(_imported_top_levels().items()):
        if top == "app" or top in sys.stdlib_module_names:
            continue
        if top in COMES_WITH:
            assert _norm(COMES_WITH[top]) in declared, f"{top} comes with {COMES_WITH[top]}, which is not declared"
            continue
        names = {_norm(d) for d in dists.get(top, [])}
        if not names & declared:
            missing.append(f"{top} (imported in {where}; installed as {sorted(names) or 'nothing'})")
    assert not missing, "imported by app/ but not in [project].dependencies: " + "; ".join(missing)
