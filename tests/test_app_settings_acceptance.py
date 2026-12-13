"""§7 rows this suite owns end to end: Identity, Idle (live effect) and Coupling.

The other rows have their proofs in the modules named for them (Singleton and Seed in
`test_app_settings_model.py`, Zone list in `test_app_settings_timezones.py`, Freeze in
`test_app_settings_freeze*.py`, and everything the service enforces in
`test_app_settings_services.py`); this module exists because those three invariants only hold
when more than one app is running at once.

Deferrals — recorded here so §7's table is honest, not silently dropped:

- Seed row, "13 denominations (6 coins, 7 notes)": the close screens are generated from the
  data (PRD criterion 15), so the denomination seed belongs to `close`.
- Tax archive row, "warning counts only active products": the screen renders the count from its
  inventory read (`GET /api/products?tax_category=…&status=active`), so the frontend suite and
  inventory's `tax_category` filter test prove it.
- Tax archive row, "archived category still resolves on old sales": the old-sale half is a
  `sales` rendering question; this app only guarantees the rate row keeps resolving.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import (
    ShortcutAction,
    ShortcutBinding,
    StoreSettings,
    TaxCategory,
    TaxRate,
)
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

PROJECT_NAME = "eixnpos"

READ_ROUTES = [
    "/api/settings/business",
    "/api/settings/localisation",
    "/api/settings/localisation/options",
    "/api/settings/tax/categories",
    "/api/settings/defaults",
    "/api/settings/interface",
    "/api/settings/security",
    "/api/settings/audit",
    "/api/settings/first-run",
]


def make_user(role: str) -> User:
    return User.objects.create(
        username="acceptance",
        display_name="ACCEPTANCE",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def admin_client() -> APIClient:
    api = APIClient()
    api.force_login(make_user(Role.ADMIN.value))
    return api


def strings_in(value) -> list[str]:
    """Every string a JSON payload carries, at any depth."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [piece for key in value for piece in strings_in(key) + strings_in(value[key])]
    if isinstance(value, (list, tuple)):
        return [piece for item in value for piece in strings_in(item)]
    return []


# ------------------------------------------------------------------------------------- identity


def test_no_seeded_value_contains_the_project_name():
    """§7 Identity: what the install ships with is neutral — never the project's own name.

    Every string the seed migration puts in the database — the settings row, both tax
    categories and their rate versions, the shortcut action catalogue — is swept here, not
    just `business_name`.
    """
    seeded_strings: list[tuple[str, str]] = []
    store = StoreSettings.objects.get()
    for field in store._meta.fields:
        value = getattr(store, field.name)
        if isinstance(value, str):
            seeded_strings.append((f"StoreSettings.{field.name}", value))
    for category in TaxCategory.objects.all():
        seeded_strings.append((f"TaxCategory.name[{category.pk}]", category.name))
    for rate in TaxRate.objects.all():
        seeded_strings.append((f"TaxRate.reason[{rate.pk}]", rate.reason or ""))
    for action in ShortcutAction:
        seeded_strings.append((f"ShortcutAction[{action.value}]", str(action.label)))
        seeded_strings.append((f"ShortcutAction.value[{action.value}]", action.value))
    for binding in ShortcutBinding.objects.all():
        seeded_strings.append((f"ShortcutBinding[{binding.pk}]", str(binding)))

    assert seeded_strings, "the seed migration must have run — an empty sweep proves nothing"
    for source, value in seeded_strings:
        assert PROJECT_NAME not in value.lower(), (
            f"{source} is seeded with the project name: {value!r}"
        )


def test_no_rendered_output_of_this_app_contains_the_project_name():
    """§7 Identity: nothing this app renders names itself — a receipt carries `business_name`."""
    api = admin_client()

    seen: list[tuple[str, str]] = []
    for route in READ_ROUTES:
        response = api.get(route)
        assert response.status_code == 200, route
        for piece in strings_in(response.json()):
            seen.append((route, piece))

    assert seen, "every read route must have rendered something for the sweep to mean anything"
    for route, piece in seen:
        assert PROJECT_NAME not in piece.lower(), f"{route} renders the project name: {piece!r}"


# ---------------------------------------------------------------------------------------- idle


def test_changing_the_window_reaches_an_existing_live_session_on_its_next_request():
    """§7 Idle: the manager's change is live — not a sign-out-and-back-in setting.

    A session already open at the old window is re-stamped by the middleware on its next
    request after the PATCH, because `users.sessions.idle_timeout_minutes()` reads
    `app_settings.services.get()` through the lazy seam on every request.
    """
    manager = make_user(Role.MANAGER.value)
    api = APIClient()
    api.force_login(manager)

    # An existing session opened under the default 15-minute window, squeezed short so the
    # next re-stamp is unambiguous.
    api.session.set_expiry(5)
    api.session.save()

    assert api.get("/api/auth/me").status_code == 200
    assert api.session.get_expiry_age() == 15 * 60, "the request before the PATCH still sees 15"

    accepted = api.patch(
        "/api/settings/security",
        {"idle_timeout_minutes": 45, "reason": "Tills are unattended longer."},
        format="json",
        HTTP_X_SUBMISSION_KEY="acceptance-idle-1",
    )
    assert accepted.status_code == 200, accepted.content
    assert accepted.json()["idle_timeout_minutes"] == 45

    # The request *after* the change — the same, already-open session — carries the new window.
    assert api.get("/api/auth/me").status_code == 200
    assert api.session.get_expiry_age() == 45 * 60, (
        "the live session never picked up the new window"
    )


# ------------------------------------------------------------------------------------ coupling


def test_importing_app_settings_services_imports_no_other_apps_models():
    """§7 Coupling, the subprocess shape of `test_core_coupling.py`: a clean interpreter
    imports the service module and no *other* app's module appears in `sys.modules`."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            # django.setup() loads the app registry; only modules pulled in *by importing the
            # service* are a leak — app_settings' own modules are the subject, not the leak.
            "baseline = set(sys.modules)",
            "importlib.import_module('eixnpos.apps.app_settings.services')",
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
    assert leaks == "[]", f"app_settings.services imported another app's modules: {leaks}"


def test_services_imports_no_other_app_by_any_import_statement():
    """§7 Coupling, statically: plain `import x` statements leak past an ImportFrom-only scan."""
    source = Path("src/eixnpos/apps/app_settings/services.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if not name.startswith("eixnpos.apps."):
                continue
            assert name.startswith("eixnpos.apps.app_settings"), (
                f"app_settings.services imports {name} — a cross-app read must go through the"
                " caller's named service function, not a direct import"
            )


def test_users_reads_app_settings_only_through_its_named_service_function():
    """§7 Coupling: the only cross-app read (`idle_timeout_minutes`) is a function-local import
    of the settings service inside users' own named function — never at module level."""
    source = Path("src/eixnpos/apps/users/sessions.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    module_level: list[ast.stmt] = []
    for node in tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
        modules = [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
        if any("app_settings" in name for name in names + modules):
            module_level.append(node)
    assert not module_level, (
        f"users/sessions.py imports app_settings at module level: {module_level} — the read must"
        " stay inside idle_timeout_minutes()"
    )
    # And the seam is really there: some function in the module reaches the service lazily.
    nested = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and "app_settings" in node.module
    ]
    assert nested, "users/sessions.py no longer reads app_settings through its named seam"
