"""The suppliers app's declared edges (spec §5 and §8 "Coupling"/"Circular import").

`inventory` will import `suppliers` for the `Product.supplier` FK, so `suppliers` must never import
`inventory` at module import time. Two checks, in the shape `test_app_settings_acceptance.py` uses:

* a clean interpreter imports `suppliers.services` and asserts no *other* app module appeared in
  `sys.modules` — the runtime direction;
* an AST read of the service module asserts every `eixnpos.apps.*` module-level import is this app
  or the kernel, and that the inventory service import is function-local. The AST check is what
  catches a conditional import a test never takes.

The static scan also refuses `eixnpos.apps.inventory.models` anywhere: a cross-app read goes through
inventory's named service function, never its models (spec/README §2.1).
"""

import ast
import subprocess
import sys
from pathlib import Path

SERVICE_MODULE = "eixnpos.apps.suppliers.services"
SERVICE_PATH = Path("src/eixnpos/apps/suppliers/services.py")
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


def test_importing_suppliers_services_in_a_clean_interpreter_imports_no_other_app():
    """§8 Coupling: a fresh interpreter imports the service and no other app module appears."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            # django.setup() loads the app registry; only modules pulled in *by importing the
            # service* are a leak — and this app's own modules are the subject, not the leak.
            "baseline = set(sys.modules)",
            f"importlib.import_module({SERVICE_MODULE!r})",
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.') and m not in baseline",
            "    and not m.startswith('eixnpos.apps.suppliers')",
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
    assert leaks == "[]", f"suppliers.services imported another app's modules: {leaks}"


def test_no_other_apps_models_are_imported_anywhere_in_the_service():
    """§8 Coupling, statically: a cross-app model import is refused even inside a function."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    for _node, name in _app_imports(tree):
        assert not name.startswith(f"{INVENTORY_PREFIX}.models"), (
            f"{SERVICE_PATH} imports {name} — cross-app reads go through inventory.services"
        )


def test_module_level_imports_stay_inside_suppliers_and_the_kernel():
    """§8 Coupling: importing the service must not drag in another feature app."""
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
            assert name.startswith("eixnpos.apps.suppliers"), (
                f"{SERVICE_PATH} imports {name} at module level — a cross-app read must be a"
                " function-local call to the owner's named service (spec §5)"
            )


def test_inventory_is_imported_inside_functions_only():
    """§5: the cycle is broken by function-local imports, never a module-level one."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    module_level = {id(node) for node in tree.body}
    found = [(node, name) for node, name in _app_imports(tree) if name.startswith(INVENTORY_PREFIX)]

    assert found, "the late inventory import is the contract; finding none means it was removed"
    for node, name in found:
        assert id(node) not in module_level, (
            f"{SERVICE_PATH} imports {name} at module level — inventory imports suppliers for"
            " the FK, so this is the cycle spec §5 forbids"
        )
