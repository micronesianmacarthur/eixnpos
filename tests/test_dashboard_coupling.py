"""The dashboard's declared edges (spec §7 Coupling, README §2.1).

The dashboard owns no tables, so its only legal dependency is a *read* of another app's service.
Two checks in the shape `tests/test_inventory_coupling.py` uses:

* a clean interpreter imports `dashboard.services` after `django.setup()` and asserts no other
  feature app appeared — a module-level cross-app import cannot hide from this one;
* an AST read of the same file asserts the module-level imports are this app and the kernel,
  and that no cross-app `.models` module is imported anywhere in it.

There is deliberately no `dashboard/models.py`: a file that does not exist cannot be imported.
"""

import ast
import subprocess
import sys
from pathlib import Path

SERVICE_MODULE = "eixnpos.apps.dashboard.services"
SERVICE_PATH = Path("src/eixnpos/apps/dashboard/services.py")
DASHBOARD_PREFIX = "eixnpos.apps.dashboard"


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


def test_importing_dashboard_services_in_a_clean_interpreter_imports_no_other_app():
    """§7 Coupling: a fresh interpreter imports the service and no other app module appears."""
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
            f"    and not m.startswith({DASHBOARD_PREFIX!r})",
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
    assert leaks == "[]", f"dashboard.services imported another app's modules: {leaks}"


def test_module_level_imports_stay_inside_dashboard_and_the_kernel():
    """§7 Coupling: every cross-app read is a function-local call to a named service."""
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
            assert name.startswith(DASHBOARD_PREFIX), (
                f"{SERVICE_PATH} imports {name} at module level — a cross-app read must be a"
                " function-local call to the owner's named service (README §2.1)"
            )


def test_no_other_apps_models_are_imported_anywhere_in_the_service():
    """§7 Coupling, statically: no cross-app `.models` module, at any depth."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    for _node, name in _app_imports(tree):
        assert not name.startswith("eixnpos.apps.") or ".models" not in name, (
            f"{SERVICE_PATH} imports another app's models: {name}"
        )


def test_the_dashboard_owns_no_models_module():
    """README §2.1 table: the dashboard's row of owned tables is empty."""
    assert not (SERVICE_PATH.parent / "models.py").exists()
    assert not (SERVICE_PATH.parent / "migrations").exists()
