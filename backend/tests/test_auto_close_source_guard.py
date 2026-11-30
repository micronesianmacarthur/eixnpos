"""Guards that no automatic or prompted close path can be reintroduced.

Requirement (T14): a register shift closes **only** when a user explicitly
completes the close/reconciliation flow. Nothing may close an open session on
a timer, at day-end/UTC midnight, from a scheduled job, from a signal, or from
a dashboard notification/prompt action.

At this commit there is no such path to delete — the inventory lives in
``research/register-auto-close-session-lifecycle.md`` and
``test_session_lifecycle.py`` already pins the *absence* of the usual suspects
(management command, background worker, ``AUTO_CLOSE`` setting, ``post_save``
receiver). This module adds the two guards that those tripwires cannot see:

1. **Source guard** — walk every non-test backend module with ``ast`` and
   require that the only code that writes the shift lifecycle fields
   (``Session.status`` / ``closed_at``, ``.update(status=...)``,
   ``.bulk_update(..., ['status'])``, raw ``UPDATE sessions_session``) is
   ``sessions/views.py`` (the explicit, authenticated close endpoint). A cron
   job, management command or signal that flips a shift must import ``Session``
   and write one of these; it fails here before it can ship.
2. **Frontend guard** — only ``ClosePage.tsx`` may issue
   ``POST /api/sessions/<id>/close/``, and that file must not contain a timer,
   so no prompt/banner can close a shift without a user submit.
3. **Runtime guard** — the close endpoint answers ``POST`` only, rejects
   anonymous callers (a background process has no authenticated request user)
   and leaves the shift open when refused; the manual POST still closes it.

When a guard fails, the fix is almost never to widen the allowlist. Add the
writer to the allowlist only when the close is triggered by an authenticated
user request, and update ADR-001 plus this docstring in the same change.
"""
import ast
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from sessions.models import Register, Session

User = get_user_model()

BACKEND_ROOT = Path(settings.BASE_DIR)
FRONTEND_SRC = BACKEND_ROOT.parent / 'frontend' / 'src'

#: The single module permitted to write the shift lifecycle fields, and the
#: only function inside it that may: ``SessionViewSet.close`` is a POST-only,
#: authenticated endpoint that records ``closed_by`` and files the Z-report
#: snapshot in the same transaction.
CLOSE_WRITER_MODULE = Path('sessions/views.py')
CLOSE_WRITER_FUNCTION = 'close'

#: Fields owned by the close transition. ``business_day`` is deliberately not
#: here: it is captured once at open and never rewritten.
LIFECYCLE_FIELDS = {'status', 'closed_at'}

#: Call attributes that write rows through the ORM.
WRITE_CALL_ATTRS = {'update', 'create', 'bulk_create', 'bulk_update'}

CLOSE_REQUEST_RE = re.compile(r"""/api/sessions/[^`'"\s]*?/close/""")
RAW_CLOSE_SQL_RE = re.compile(
    r'(?i)\bupdate\s+["\']?sessions_session["\']?\s+set\b'
)


def _iter_backend_modules():
    """Yield ``(relative_path, path, source, ast)`` for shippable modules.

    Migrations and tests are excluded: a migration writes historical rows once,
    and tests construct closed fixtures directly on purpose.
    """
    for path in sorted(BACKEND_ROOT.rglob('*.py')):
        rel = path.relative_to(BACKEND_ROOT)
        if {'migrations', 'tests', 'node_modules'} & set(rel.parts):
            continue
        # Test modules live both in ``tests/`` and next to their app
        # (``dashboard/tests.py``, ``sessions/test_*.py``); fixture builders
        # there set ``status=closed`` on purpose.
        if (
            rel.stem == 'tests'
            or rel.stem.startswith('test_')
            or rel.stem.endswith('_test')
            or rel.name in {'manage.py', 'settings_pg.py'}
        ):
            continue
        source = path.read_text(encoding='utf-8')
        yield rel, path, source, ast.parse(source, filename=str(path))


def _imports_session(tree):
    """True when the module imports the shift model (any import style)."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ''
        if not module.endswith('models') and module != 'sessions':
            continue
        if any(alias.name == 'Session' for alias in node.names):
            return True
    return False


def _enclosing_function(tree):
    """Map line number -> name of the innermost enclosing function."""
    owners = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for child in ast.walk(node):
            line = getattr(child, 'lineno', None)
            if line is not None:
                # Inner definitions win because they are visited later.
                owners[line] = node.name
    return owners


def _lifecycle_writes(tree, source):
    """Return ``(line, description)`` for every shift lifecycle write."""
    owners = _enclosing_function(tree)
    writes = []

    for node in ast.walk(tree):
        # ``session.status = ...`` / ``shifts[i].closed_at = ...``
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and target.attr in LIFECYCLE_FIELDS:
                    writes.append((
                        node.lineno,
                        f'{target.attr} = ... in {owners.get(node.lineno, "<module>")}',
                    ))

        # ``Session.objects.filter(...).update(status='closed')`` and friends.
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in WRITE_CALL_ATTRS:
                for keyword in node.keywords:
                    if keyword.arg in LIFECYCLE_FIELDS:
                        writes.append((
                            node.lineno,
                            f'.{attr}({keyword.arg}=...) in '
                            f'{owners.get(node.lineno, "<module>")}',
                        ))
            # ``bulk_update(shifts, ['status', ...])``
            if attr == 'bulk_update':
                for arg in node.args:
                    if isinstance(arg, (ast.List, ast.Tuple)) and any(
                        isinstance(elt, ast.Constant) and elt.value in LIFECYCLE_FIELDS
                        for elt in arg.elts
                    ):
                        writes.append((
                            node.lineno,
                            'bulk_update([...lifecycle fields...]) in '
                            f'{owners.get(node.lineno, "<module>")}',
                        ))

        # Raw SQL escape hatch: ``cursor.execute("UPDATE sessions_session ...")``.
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'execute'
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and RAW_CLOSE_SQL_RE.search(node.args[0].value)
        ):
            writes.append((node.lineno, 'raw UPDATE sessions_session'))

    return sorted(set(writes))


class NoAutomaticCloseSourceGuardTests(TestCase):
    """Static tripwires over the shipped backend and frontend source."""

    def test_only_the_close_endpoint_writes_the_shift_lifecycle(self):
        offenders = []
        for rel, path, source, tree in _iter_backend_modules():
            if not _imports_session(tree):
                continue
            writes = _lifecycle_writes(tree, source)
            if rel == CLOSE_WRITER_MODULE:
                # Inside the sanctioned module only SessionViewSet.close may
                # touch the lifecycle fields.
                stray = [
                    (line, what) for line, what in writes
                    if not what.endswith(f'in {CLOSE_WRITER_FUNCTION}')
                ]
                offenders.extend(f'{rel}:{line}: {what}' for line, what in stray)
                continue
            offenders.extend(f'{rel}:{line}: {what}' for line, what in writes)

        self.assertEqual(
            offenders, [],
            'A shift lifecycle field (status / closed_at) is written outside '
            'SessionViewSet.close:\n  ' + '\n  '.join(offenders) +
            '\n\nA register shift may only close when a user explicitly '
            'submits the close/reconciliation flow. A timer, scheduled job, '
            'management command, signal or dashboard action must never flip an '
            'open session to closed. If this writer is genuinely part of an '
            'authenticated user request (and ADR-001 was updated), extend '
            'CLOSE_WRITER_MODULE / CLOSE_WRITER_FUNCTION deliberately.',
        )

    def test_only_the_close_page_issues_a_close_request(self):
        callers = []
        for path in sorted(
            list(FRONTEND_SRC.rglob('*.ts')) + list(FRONTEND_SRC.rglob('*.tsx'))
        ):
            if 'node_modules' in path.parts:
                continue
            source = path.read_text(encoding='utf-8')
            if CLOSE_REQUEST_RE.search(source):
                callers.append(path.relative_to(FRONTEND_SRC).as_posix())

        self.assertEqual(
            callers, ['ClosePage.tsx'],
            'Only the close/reconciliation page may POST to the close '
            f'endpoint; found: {callers}. A dashboard banner, modal or prompt '
            'must link INTO the close flow (where the user counts the drawer '
            'and confirms), never close a shift on its own.',
        )

    def test_no_timer_drives_the_close_request(self):
        source = (FRONTEND_SRC / 'ClosePage.tsx').read_text(encoding='utf-8')
        timers = [
            token for token in ('setInterval', 'setTimeout')
            if token in source
        ]
        self.assertEqual(
            timers, [],
            'ClosePage.tsx contains a timer (' + ', '.join(timers) + '). The '
            'close must be driven by an explicit form submit; a timer here is '
            'how "closes itself at midnight" regressions return.',
        )


class DashboardNoticeDoesNotCloseTests(TestCase):
    """The dashboard's "unclosed shift from an earlier day" notice is read-only.

    The notice exists so staff can *find* a shift left open overnight and open
    the manual close flow. Rendering it (or hammering the endpoint) must never
    flip the shift to closed — that would be the "dashboard notification
    auto-closes the session" regression this task exists to prevent.
    """

    def setUp(self):
        self.register = (
            Register.objects.order_by('id').first()
            or Register.objects.create(name='Test Register')
        )
        self.manager = User.objects.create_user(
            username='dashboard_manager', password='***', role='manager'
        )
        self.register.cashiers.add(self.manager)
        self.client = APIClient()
        self.client.force_authenticate(self.manager)

    def test_previous_day_notice_leaves_the_shift_open(self):
        stale = Session.objects.create(
            cashier=self.manager,
            starting_cash=Decimal('50.00'),
            register=self.register,
            business_day=date.today() - timedelta(days=1),
        )

        for _ in range(3):
            response = self.client.get('/api/dashboard/sessions/current/')
            self.assertEqual(response.status_code, 200, response.data)
            listed = response.data['previous_day_sessions']
            self.assertEqual(
                [row['session_id'] for row in listed], [stale.id],
                'The earlier-day open shift must stay visible so a human can '
                'close it — the dashboard prompt must not close it for them.',
            )

        stale.refresh_from_db()
        self.assertEqual(stale.status, Session.STATUS_OPEN)
        self.assertIsNone(stale.closed_at)
        self.assertIsNone(stale.closed_by)


class ManualCloseStillWorksTests(TestCase):
    """The explicit close keeps working — and only via an authenticated POST."""

    def setUp(self):
        self.register = (
            Register.objects.order_by('id').first()
            or Register.objects.create(name='Test Register')
        )
        self.user = User.objects.create_user(
            username='closer', password='***', role='manager'
        )
        self.register.cashiers.add(self.user)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _open_session(self, day=None):
        session = Session.objects.create(
            cashier=self.user,
            starting_cash=Decimal('100.00'),
            register=self.register,
            business_day=day or date.today(),
        )
        self.assertEqual(session.status, Session.STATUS_OPEN)
        return session

    def _url(self, session):
        return f'/api/sessions/{session.id}/close/'

    def test_close_endpoint_answers_post_only(self):
        """A background process cannot "close" a shift with a read verb."""
        for index, method in enumerate(('get', 'put', 'patch', 'delete')):
            with self.subTest(method=method):
                # Distinct business days: one open shift per register/day.
                session = self._open_session(
                    day=date.today() - timedelta(days=index)
                )
                response = getattr(self.client, method)(self._url(session))
                self.assertEqual(response.status_code, 405, response.data)
                session.refresh_from_db()
                self.assertEqual(session.status, Session.STATUS_OPEN)
                self.assertIsNone(session.closed_at)
                self.assertIsNone(session.closed_by)

    def test_anonymous_close_request_is_rejected_and_shifts_stay_open(self):
        """No request user => no closer => the close must not happen."""
        session = self._open_session()
        anonymous = APIClient()
        response = anonymous.post(
            self._url(session), {'counts': {'fifties': 2}}, format='json'
        )
        self.assertIn(response.status_code, (401, 403), response.data)
        session.refresh_from_db()
        self.assertEqual(session.status, Session.STATUS_OPEN)
        self.assertIsNone(session.closed_at)
        self.assertIsNone(session.closed_by)

    def test_explicit_manual_post_still_closes_and_records_the_closer(self):
        session = self._open_session()
        response = self.client.post(
            self._url(session), {'counts': {'fifties': 2}}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.data)
        session.refresh_from_db()
        self.assertEqual(session.status, Session.STATUS_CLOSED)
        self.assertEqual(session.closed_by, self.user)
        self.assertIsNotNone(session.closed_at)
        self.assertEqual(session.counted_cash, Decimal('100.00'))
