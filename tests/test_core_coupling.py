"""The kernel imports no app module — importing `eixnpos.core.*` stays a closed world (§7 Coupling).

Two directions are checked. The import test runs in a clean subprocess with the real settings:
if any core module reached into `eixnpos.apps.*`, the module would appear in `sys.modules` after
importing every core module. The AST test reads the same package as source, so a conditional or
function-local import of an app module fails here even when no test ever takes that branch.
"""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

CORE_PACKAGE = "eixnpos.core"
CORE_DIR = Path("src/eixnpos/core")

CORE_MODULES = [f"{CORE_PACKAGE}.{p.stem}" for p in CORE_DIR.glob("*.py") if p.stem != "__init__"]

#: Source modules of the kernel. Migrations are frozen snapshots, not live code.
KERNEL_FILES = sorted(p for p in CORE_DIR.glob("*.py") if p.stem != "__init__")


def test_importing_every_core_module_imports_no_app_module():
    """In a fresh interpreter: import all of core, then look for any app module in sys.modules."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            # django.setup() imports every installed app; only modules added *by importing
            # core* are a leak. Feature apps legitimately load with the app registry.
            "baseline = set(sys.modules)",
            *[f"importlib.import_module({m!r})" for m in CORE_MODULES],
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.') and m not in baseline",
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
    assert leaks == "[]", f"eixnpos.core imported app modules: {leaks}"


def test_no_core_source_file_imports_an_app_module():
    """Statically: no `import eixnpos.apps.*` / `from eixnpos.apps.* import …` in core source."""
    for path in KERNEL_FILES:
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith("eixnpos.apps"), (
                    f"{path} imports {name} — the kernel must not import an app module"
                )


@pytest.mark.django_db
def test_settings_register_core_only_as_installed_core_apps():
    """The kernel is one app; a second core-level app in INSTALLED_APPS is a spec change."""
    from django.conf import settings

    core_apps = [a for a in settings.INSTALLED_APPS if a.startswith("eixnpos.core")]
    assert core_apps == [CORE_PACKAGE]
