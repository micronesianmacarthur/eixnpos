"""The inventory service's declared edges (spec §9 "Coupling", README §2.1).

Two checks in the shape `tests/test_suppliers_coupling.py` uses:

* a clean interpreter imports `inventory.services` and asserts no *other* app module appeared in
  `sys.modules` — the runtime direction, so a module-level cross-app import cannot hide;
* an AST read of the module asserts every `eixnpos.apps.*` import is either this app, the kernel,
  or a **function-local** named service read, and that no other app's `models` is imported
  anywhere. The AST check is what catches a conditional import a test never takes.
"""

import ast
import subprocess
import sys
from pathlib import Path

SERVICE_MODULE = "eixnpos.apps.inventory.services"
SERVICE_PATH = Path("src/eixnpos/apps/inventory/services.py")
INVENTORY_PREFIX = "eixnpos.apps.inventory"


def _app_imports(tree: ast.Module) -> list[tuple[ast.stmt, str]]:
    """Every `import eixnpos.apps.…` / `from eixnpos.apps.… import …` with its statement node."""
    found: list[tuple[ast.stmt, str]] = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if name.startswith("eixnpos.apps."):
                found.append((node, name))
    return found


def test_importing_inventory_services_in_a_clean_interpreter_imports_no_other_app():
    """§9 Coupling: a fresh interpreter imports the service and no other app module appears."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            # django.setup() loads every installed app's models; only modules added *by
            # importing the service* are a leak. This app's own modules are the subject.
            "baseline = set(sys.modules)",
            f"importlib.import_module({SERVICE_MODULE!r})",
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.') and m not in baseline",
            f"    and not m.startswith({INVENTORY_PREFIX!r})",
            ")",
            "print(json.dumps(leaks))",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),
            "PYTHONPATH": "src",
            "DJANGO_SETTINGS_MODULE": "eixnpos.settings.dev",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    leaks = proc.stdout.strip()
    assert leaks == "[]", f"inventory.services imported another app's modules: {leaks}"


def test_no_other_apps_models_are_imported_anywhere_in_the_service():
    """§9 Coupling, statically: a cross-app model or package import is refused outright."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    for _node, name in _app_imports(tree):
        if name.startswith(INVENTORY_PREFIX):
            continue
        assert name.endswith(".services"), (
            f"{SERVICE_PATH} imports {name} — cross-app reads go through a named service only"
        )


def test_module_level_imports_stay_inside_inventory_and_the_kernel():
    """§9 Coupling: importing the service must not drag in another feature app."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    for node in tree.body:
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if not name.startswith("eixnpos.apps."):
                continue
            assert name.startswith(INVENTORY_PREFIX), (
                f"{SERVICE_PATH} imports {name} at module level — a cross-app read must be a"
                " function-local call to the owner's named service (README §2.1)"
            )


def test_the_app_settings_read_is_function_local_and_named():
    """README §2.1: `inventory → app_settings` is a read of the owner's service, not a model."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    module_level = {id(node) for node in tree.body}
    found = [
        (node, name)
        for node, name in _app_imports(tree)
        if name.startswith("eixnpos.apps.app_settings")
    ]

    assert found, "the tax-band read is the contract; finding none means it was removed"
    for node, name in found:
        assert name == "eixnpos.apps.app_settings.services", (
            f"{SERVICE_PATH} imports {name} — a cross-app read is a named service call"
        )
        assert id(node) not in module_level, (
            f"{SERVICE_PATH} imports {name} at module level — importing this module would then"
            " load another app's modules (spec §9 Coupling)"
        )
