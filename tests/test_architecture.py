"""Keeps the module layering from drifting: lower layers must not import higher ones."""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
HIGHER = ("app.features", "app.portal", "app.deps", "app.routes", "app.main")


def _imports(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
        elif isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
    return found


def test_core_llm_and_schemas_do_not_import_features():
    offenders = [
        f"{path.relative_to(APP)} imports {module}"
        for path in [*(APP / "core").glob("*.py"), *(APP / "llm").glob("*.py"), APP / "schemas.py"]
        for module in _imports(path) if module.startswith(HIGHER)
    ]
    assert not offenders, offenders


def test_features_only_depend_on_the_features_they_are_meant_to():
    shared = {"documents"}  # Parsed documents and storage are read by chat, analysis and compare.
    pairs = {("compare", "analysis")}  # Compare reuses the analysis summaries.
    offenders = []
    for path in (APP / "features").rglob("*.py"):
        feature = path.relative_to(APP / "features").parts[0]
        for module in _imports(path):
            parts = module.split(".")
            if module.startswith("app.features.") and parts[2] != feature and parts[2] not in shared and (feature, parts[2]) not in pairs:
                offenders.append(f"{path.relative_to(APP)} imports {module}")
    assert not offenders, offenders
