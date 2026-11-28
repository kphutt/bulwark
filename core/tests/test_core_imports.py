"""The core must never import a game pack (decisions 0002 and 0003).

The core-only test hook runs this file with only bulwark-core installed, so a stray import fails
there at once. This test also reads the core's source, so it catches an import that only runs
inside a function, which a plain import of the package would miss.
"""

import ast
from pathlib import Path

import bulwark_core

CORE_SRC = Path(bulwark_core.__file__).parent


def imported_modules(source: Path) -> set[str]:
    """Return the top-level names of every module a source file imports."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_core_source_imports_no_pack() -> None:
    sources = sorted(CORE_SRC.rglob("*.py"))
    assert sources, f"no Python files found under {CORE_SRC}"
    for source in sources:
        packs = {
            name
            for name in imported_modules(source)
            if name.startswith("bulwark_") and name != "bulwark_core"
        }
        assert not packs, f"{source.name} imports a game pack: {sorted(packs)}"


def test_imported_modules_sees_nested_imports(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text(
        "import os\n"
        "def f():\n"
        "    from bulwark_mindustry.server import main\n"
        "    import bulwark_other.thing\n",
        encoding="utf-8",
    )
    assert imported_modules(source) == {"os", "bulwark_mindustry", "bulwark_other"}
