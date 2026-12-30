"""The deployment surface: the container's start path and the compose file (ADR 0034).

Three things are worth proving without a Docker daemon:

- the image's start path runs `collectstatic` and then the server — never `migrate`, which is an
  explicit step of a first start, a deploy and an upgrade (deployment.md §7) — and stops when a
  step fails, so it never serves without its static files;
- `compose.yaml` says what docs/ops/deployment.md §3-§4 says: no published database port, pinned
  tags, the host paths, `.env` consumed and no secret written into the file;
- `/healthz` says whether the till is usable, which is a question about the schema and not only
  about the connection (deployment.md §8): a pending migration reads `503`.

The compose half shells out to `docker compose config`, which parses and interpolates without a
daemon, so it runs in CI as well as on a machine that has Compose. The health check reads the test
database the rest of the suite uses.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from django.db import OperationalError, connection
from django.db.migrations.recorder import MigrationRecorder
from django.test import Client

REPO = Path(__file__).resolve().parent.parent
ENTRYPOINT = REPO / "scripts" / "docker-entrypoint.sh"
COMPOSE = REPO / "compose.yaml"
ENV_EXAMPLE = REPO / ".env.example"
DOCKERFILE = REPO / "Dockerfile"

#: ADR 0028 §2 / deployment.md §3 — the whole list a `.env` carries, and nothing else.
DOCUMENTED_VARIABLES = {
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DJANGO_SECRET_KEY",
    "DJANGO_DEBUG",
    "DJANGO_ALLOWED_HOSTS",
}


# ------------------------------------------------------------------- the container's start path


def _shim(directory: Path, name: str, log: Path, fail_on: str | None = None) -> None:
    """A stand-in command that records its argv, and exits 7 when `fail_on` appears in it."""
    lines = ["#!/bin/sh", f'printf "%s %s\\n" "{name}" "$*" >> "{log}"']
    if fail_on:
        lines.append(f'case "$*" in *{fail_on}*) exit 7 ;; esac')
    path = directory / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o755)


def _run_entrypoint(tmp_path: Path, *, failing: str | None = None) -> tuple[int, list[str]]:
    """Run the image's entrypoint against recording shims; answer its status and the calls made."""
    log = tmp_path / "calls.log"
    log.touch()
    shims = tmp_path / "bin"
    shims.mkdir()
    _shim(shims, "python", log, fail_on=failing)
    _shim(shims, "gunicorn", log, fail_on=failing)

    environment = {
        **os.environ,
        "PATH": f"{shims}:{os.environ['PATH']}",
        # No `.venv` here, so the script's own prepend is a path that does not exist and the shims
        # below win — the start path is exercised exactly as it is written.
        "APP_DIR": str(tmp_path),
    }
    completed = subprocess.run(
        ["sh", str(ENTRYPOINT)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return completed.returncode, log.read_text(encoding="utf-8").splitlines()


def test_the_start_path_collects_static_then_serves(tmp_path):
    """deployment.md §5/§7: collectstatic, then the server — and no `migrate` anywhere."""
    status, calls = _run_entrypoint(tmp_path)

    assert status == 0
    assert [call.split()[:3] for call in calls[:1]] == [["python", "manage.py", "collectstatic"]]
    assert calls[1].startswith("gunicorn eixnpos.wsgi:application")
    # ADR 0034 §6: migrations are never applied by the start path, so a restart cannot move the
    # schema and `up -d` cannot run ahead of the dump that guards an upgrade (ADR 0029 §3).
    assert not any("migrate" in call for call in calls)
    # ADR 0034: sync workers, three by default, and a request timeout instead of a held worker.
    assert "--worker-class sync" in calls[1]
    assert "--workers 3" in calls[1]
    assert "--timeout 120" in calls[1]


def test_the_entrypoint_never_migrates():
    """deployment.md §7: putting `migrate` back into the script is the defect, so check the text."""
    text = ENTRYPOINT.read_text(encoding="utf-8")

    assert "manage.py migrate" not in text
    # Stronger than the literal: no line the shell would run may mention a migration at all.
    executed = [
        line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]
    assert not any("migrate" in line for line in executed), executed


def test_a_failed_collectstatic_stops_the_container_before_the_server(tmp_path):
    status, calls = _run_entrypoint(tmp_path, failing="collectstatic")

    assert status == 7
    assert [call.split()[:2] for call in calls] == [["python", "manage.py"]]
    assert not any(call.startswith("gunicorn") for call in calls)


# ------------------------------------------------------------------------------- the image build

needs_compose = pytest.mark.skipif(
    shutil.which("docker") is None, reason="docker compose is not installed"
)


def _compose_config(tmp_path: Path) -> dict:
    """`docker compose config` for the real file, resolved against `.env.example` as the `.env`."""
    fixture = tmp_path / "deployment"
    fixture.mkdir()
    (fixture / "compose.yaml").write_text(COMPOSE.read_text(encoding="utf-8"), encoding="utf-8")
    # The compose file consumes `.env`; the example *is* a valid `.env`, which is the audit the
    # task asks for, run as a test rather than a reading exercise.
    (fixture / ".env").write_text(ENV_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")

    completed = subprocess.run(
        ["docker", "compose", "-f", "compose.yaml", "config", "--format", "json"],
        cwd=fixture,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@needs_compose
def test_the_compose_file_describes_the_documented_install(tmp_path):
    """deployment.md §3-§4: two services, one published port, three host paths, pinned tags."""
    config = _compose_config(tmp_path)
    app, db = config["services"]["app"], config["services"]["db"]

    assert set(config["services"]) == {"app", "db"}
    assert config["services"]["app"]["depends_on"] == {
        "db": {"condition": "service_healthy", "required": True}
    }

    # `app` publishes 8089 and serves on 8000 behind it; `db` publishes nothing at all, because it
    # is reachable only from `app` over the compose network (ADR 0026 §3).
    assert [(port["published"], port["target"], port["protocol"]) for port in app["ports"]] == [
        ("8089", 8000, "tcp")
    ]
    assert not db.get("ports")

    # Both tags are pinned, and neither is `latest` — the pin is what makes a rollback possible
    # (ADR 0029 §4).
    for service in (app, db):
        tag = service["image"].rsplit(":", 1)[-1]
        assert re.fullmatch(r"\d+\.\d+(\.\d+)?", tag), service["image"]

    # The three host paths of deployment.md §3, mounted where the app expects them, as bind
    # mounts: the owner finds the dump in `<deployment-dir>/export` without a second command,
    # and uploaded media lives under `<deployment-dir>/data/media` rather than in the container.
    assert {volume["target"] for volume in app["volumes"]} == {"/export", "/app/media"}
    assert {volume["target"] for volume in db["volumes"]} == {"/var/lib/mysql"}
    assert {volume["type"] for volume in app["volumes"] + db["volumes"]} == {"bind"}
    assert "./export:/export" in COMPOSE.read_text(encoding="utf-8")
    assert "./data/media:/app/media" in COMPOSE.read_text(encoding="utf-8")
    assert "./data/mysql:/var/lib/mysql" in COMPOSE.read_text(encoding="utf-8")

    # Deployment facts, not secrets, come from this file: the service name and its own port.
    assert app["environment"]["DB_HOST"] == "db"
    assert app["environment"]["DB_PORT"] == "3306"

    # The healthcheck is the documented one (deployment.md §8), on both services.
    assert "/healthz" in " ".join(app["healthcheck"]["test"])
    assert any("mysqladmin ping" in part for part in db["healthcheck"]["test"])

    # Logs may not fill the host's disk (deployment.md §8).
    for service in (app, db):
        assert set(service["logging"]["options"]) == {"max-size", "max-file"}


@needs_compose
def test_the_compose_file_carries_no_secret():
    """ADR 0028: the file holds the names of the secrets and never a value."""
    raw = COMPOSE.read_text(encoding="utf-8")

    assert "change-me" not in raw
    # Django's secrets arrive through `env_file`, so compose never names them at all…
    assert "env_file:" in raw
    assert "DJANGO_SECRET_KEY" not in raw
    # …and the database's two appear only as interpolations of the one value in `.env`.
    assert "${DB_PASSWORD:?" in raw
    for name in ("MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD"):
        assignments = [
            line.strip() for line in raw.splitlines() if line.strip().startswith(f"{name}:")
        ]
        assert assignments, name
        for line in assignments:
            assert "${" in line, f"{name} is written into compose.yaml: {line}"


@needs_compose
def test_the_app_image_and_the_database_image_share_one_mysql_version(tmp_path):
    """ADR 0026 §4: the app carries the client, from the same pinned image the server runs."""
    config = _compose_config(tmp_path)
    server = config["services"]["db"]["image"]

    copied = re.findall(
        r"COPY --from=(\S+) /usr/bin/mysqldump", DOCKERFILE.read_text(encoding="utf-8")
    )
    assert copied == [server]


def test_the_image_asserts_the_app_settings_reference_data_is_present():
    """deployment.md §5 build-time guards: the image carries the currency and timezone fixtures.

    An image built without `src/eixnpos/apps/app_settings/data/` passes every start-up check and
    then answers the close report — and the localisation tab — with a 500 (the report looks the
    currency symbol up in `currencies.json`), which is how it was found: on a live install, after
    a closed day. The Dockerfile's `RUN test -f ...` lines turn that into a build failure.
    """
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert "test -f src/eixnpos/apps/app_settings/data/currencies.json" in dockerfile
    assert "test -f src/eixnpos/apps/app_settings/data/timezones.json" in dockerfile


# ------------------------------------------------------------------------------- the env example


def test_the_env_example_lists_exactly_the_documented_variables():
    """ADR 0028 §2 / deployment.md §3: six names, and no seventh invented by the deployment."""
    assigned = {
        line.split("=", 1)[0]
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
    }

    assert assigned == DOCUMENTED_VARIABLES


# ------------------------------------------------------------------------------- the health report


@pytest.mark.django_db
def test_the_healthcheck_reports_a_migrated_schema():
    """§8: a ready till is the connection **and** an applied schema, in one answer."""
    response = Client().get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": True, "schema": True}


@pytest.mark.django_db
def test_a_pending_migration_reads_unhealthy_rather_than_ready():
    """§8: an unmigrated install answered the connection and refused every API call.

    The migration's record is removed inside this test's transaction (the shipped schema itself is
    untouched), so the plan the check computes is the one a database with that migration pending
    produces — Django's own machinery, unpatched, exactly as the deployed check runs it.
    """
    applied = MigrationRecorder(connection).migration_qs.order_by("-applied").first()
    assert applied is not None, "the test database is migrated, so it has a record to unapply"

    client = Client()
    assert client.get("/healthz").json() == {"status": "ok", "db": True, "schema": True}

    MigrationRecorder.Migration.objects.filter(pk=applied.pk).delete()

    response = client.get("/healthz")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": True, "schema": False}


@pytest.mark.django_db
def test_a_database_that_does_not_answer_is_unhealthy_with_no_schema_verdict(monkeypatch):
    """§8: with no connection there is no schema to ask about, so both flags are false."""

    class Unreachable:
        @staticmethod
        def ensure_connection():
            raise OperationalError("the database is gone")

    monkeypatch.setattr("eixnpos.urls.connection", Unreachable())
    response = Client().get("/healthz")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": False, "schema": False}
