# The shop's image: Django, the built SPA and the admin, served from one origin by gunicorn
# (docs/ops/deployment.md §5, ADR 0014, ADR 0034). Two stages: the SPA is compiled once, in the
# build, and never at runtime.

# --- stage 1: the SPA -------------------------------------------------------------------------
# `npm ci` installs exactly the lockfile's tree, so a rebuild of the same tag compiles the same
# assets. `npm run build` is `tsc --noEmit && vite build && check-external-urls.mjs`, so a
# reintroduced CDN reference fails the image build rather than review (deployment.md §5).
FROM node:22-slim AS web

WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# --- stage 2: the app -------------------------------------------------------------------------
FROM python:3.14-slim AS runtime

# uv is the lockfile's own resolver; its version is pinned here rather than floated, because a new
# uv in the middle of a shop install is a change nobody asked for.
COPY --from=ghcr.io/astral-sh/uv:0.12.16 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    DJANGO_SETTINGS_MODULE=eixnpos.settings.prod

WORKDIR /app

# The virtualenv the image runs from, put on PATH for every process and not only for the
# entrypoint: `docker compose exec app python manage.py …` is a documented step
# (docs/ops/deployment.md §6), and it must not depend on the operator remembering `.venv/bin`.
ENV VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

# Two sets of packages, in one layer:
#   * the WeasyPrint runtime the close report needs — pango/cairo/pixbuf/harfbuzz/fonts
#     (ADR 0008, deployment.md §5). Without them `/api/close/{session}/report.pdf` is a 500.
#     `libharfbuzz-subset0` is the library the pinned WeasyPrint 70 uses to subset fonts into the
#     PDF; without it every render falls back to fontTools and logs a warning (§5's list is a
#     floor — the renderer asks for this one by name);
#   * the compiler and the MySQL client's headers that `mysqlclient` needs to build, since the
#     wheel is source-only. They are purged again below, so the image ships the runtime set only.
# `libmariadb3` is named explicitly so the purge-and-autoremove keeps it: it is the shared library
# `mysqlclient` loads at runtime, not a build artefact.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        pkg-config \
        default-libmysqlclient-dev \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        libharfbuzz0b \
        libharfbuzz-subset0 \
        libffi8 \
        libfontconfig1 \
        fonts-dejavu-core \
        libmariadb3 \
        # `mysql` (the client the restore loads with, ADR 0033 §3) links this from the OL9 image it
        # is copied from; `mysqldump` does not, which is why the backup worked and the first restore
        # failed on a missing libncurses.so.6. Named explicitly so the purge-and-autoremove keeps it.
        libncurses6 \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first, on their own layer: a source change must not reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project \
    && apt-get purge -y --auto-remove build-essential pkg-config default-libmysqlclient-dev \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# ADR 0026 §4: the dump runs inside `app`, so the client `mysqldump` invokes is part of this image.
# It is MySQL's own client, copied from the same pinned image the `db` service runs — not Debian's
# `mariadb-dump`, which refuses the dump's `--set-gtid-purged=OFF` ("unknown variable") and would
# fail every backup. **`mysql` comes with it**: ADR 0033 §3 loads a restore with the same client
# (`MYSQL_RESTORE_BIN`, default `mysql`), and shipping only the dumper made every restore fail with
# "could not run 'mysql'" — the drill that found it restored nothing on the first attempt. The
# version checks turn an incompatible base image into a build failure instead of a failed backup or
# a failed restore the night after a deploy.
COPY --from=mysql:8.4.13 /usr/bin/mysqldump /usr/bin/mysql /usr/local/bin/
RUN mysqldump --version && mysql --version

COPY manage.py ./
COPY src ./src
# The reference data the currency and timezone lists are read from (`app_settings/fixtures.py`)
# is committed under `src/eixnpos/apps/app_settings/data/`. An image built without it passes every
# start-up check and then answers the close report — and the localisation tab — with a 500, because
# the report looks the currency symbol up there: `FileNotFoundError: .../data/currencies.json` inside
# `_currency_symbol`, rendered as `pdf_render_failed` (found on a live install, after a closed day).
# The build asserts the two files, the way the mysqldump check above asserts the client.
RUN test -f src/eixnpos/apps/app_settings/data/currencies.json \
    && test -f src/eixnpos/apps/app_settings/data/timezones.json
RUN uv sync --frozen --no-dev \
    && .venv/bin/python -c "import pathlib, eixnpos; p = pathlib.Path(eixnpos.__file__).resolve(); assert str(p).startswith('/app/src/'), p"

# The SPA shell and its hashed assets, as `collectstatic` collects them. `settings.base` is the
# settings module here, and deliberately: collecting static files touches no database and needs no
# secret, while `settings.prod` refuses to import without them — which is the point of ADR 0028.
COPY --from=web /web/dist ./web/dist
RUN DJANGO_SETTINGS_MODULE=eixnpos.settings.base .venv/bin/python manage.py collectstatic --noinput

# MEDIA_ROOT (the business logo) and the export volume's mount point; the directory is created
# here so a missing mount is a clear "not a directory" rather than an obscure write failure.
RUN mkdir -p /app/media /export

COPY scripts/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
