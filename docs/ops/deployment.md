# Deployment — v1

How the shop's install is built, configured and started. Decisions behind it: [ADR 0026](../adr/0026-mysql-is-its-own-container.md) (two containers), [ADR 0027](../adr/0027-plain-http-on-shop-lan.md) (plain HTTP on the LAN), [ADR 0028](../adr/0028-one-env-file-holds-the-secrets.md) (one `.env`), [ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md) (manual upgrades), [ADR 0014](../adr/0014-single-origin-deployment.md) (one origin).

## 1. What runs

One shop host, two containers started together by one compose file:

| Service | Image | Serves |
| --- | --- | --- |
| `app` | this repository, pinned tag | Django, the built SPA at `/`, the API at `/api/`, the admin at `/admin/` |
| `db` | MySQL 8.4 LTS, pinned tag | the database, on a named volume, **no host port** |

No second web server, no reverse proxy, no CDN. Phones and tablets are read clients on the same LAN ([`../base.md`](../base.md) "Deployment profile").

## 2. Host requirements

- **Any machine that runs Docker** — Windows 10/11 or macOS with Docker Desktop, or Linux with Docker Engine and the Compose plugin. The shop's workstation or a small always-on machine on the shop LAN.
- **The host OS does not enter the application.** The images are Linux images and Docker supplies their runtime, so the app behaves identically on every host. No host path is baked into the image, the database, export and media directories are mounted volumes, and every command in these runbooks works in `cmd`, PowerShell and a POSIX shell alike.
- A fixed IP, or a DHCP reservation — every client's bookmark points at `http://<host>:8089`, and an IP that moves is a support call.
- Three volumes of disk: the MySQL data path, the backup export directory, and the media directory (the business logo and any product photos).
- WPA2 Wi-Fi with no guest or open SSID on the same segment ([ADR 0027](../adr/0027-plain-http-on-shop-lan.md)).
- Outbound internet is needed **only** to pull images. At runtime nothing external is contacted.

## 3. Files on the host

```
<deployment-dir>/compose.yaml    # services, volume paths, image tags, no secrets
<deployment-dir>/.env            # readable by the shop's login account only (ADR 0028)
<deployment-dir>/data/mysql/     # the database volume's host path
<deployment-dir>/data/media/     # uploaded media (the business logo, future product photos)
<deployment-dir>/export/                           # backup export directory (the app writes dumps here)
<deployment-dir>/export/reports/accounting/01-raw/ # the accountant's file per closed session (close-S-000012.json)
```

`<deployment-dir>` is any directory the shop's login account owns — `/srv/eixnpos` on Linux or macOS, `C:\eixnpos` on Windows. Inside the containers these are always POSIX paths (the export directory appears as `/export`, per [`../prd/app-settings.md`](../prd/app-settings.md) §6.3, and the media directory as `/app/media`); the app never sees a Windows path, and nothing in the image depends on the host's layout. Media persists on the host across rebuilds and container replacements: the business logo today and product photos when they arrive live in `data/media/`, never in the image or a container's writable layer. `export/reports/accounting/01-raw/` is where every committed close writes the accountant's JSON file ([ADR 0035](../adr/0035-close-report-written-as-json-for-the-accountant.md), [ADR 0038](../adr/0038-accountant-file-lands-in-reports-accounting-01-raw.md)) — one file per closed session, inside the export directory so the copy the owner already takes off the machine carries dumps and reports alike. It is the `01-raw` stage of the accountant's pipeline: the app creates that drop directory when it is missing and never creates, reads or cleans the later stages (`02-cleaned` … `05-reports`), which belong to the accountant's agent.

`.env` carries `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS=<host-ip>,localhost`. The app refuses to start without the secret key or the database password; the image carries no default for either.

The backup path reads two more deployment facts from the same environment: `BACKUP_EXPORT_DIR` (default `/export`, the container-side path of the export directory above) and `MYSQLDUMP_BIN` (default `mysqldump`). The restore reads `MYSQL_RESTORE_BIN` (default `mysql`) — **both binaries are the same MySQL client, copied into `app` from the pinned `db` image** ([ADR 0026](../adr/0026-mysql-is-its-own-container.md) §4, [ADR 0033](../adr/0033-restore-runs-in-process-behind-maintenance-mode.md) §3), which is why one prerequisite covers dumping and loading alike: an image that can dump can restore, and an image missing one of them fails its first drill. Both have the runbook's value as their default, so a standard install sets neither; a deployment that mounts the volume elsewhere overrides the first, and so may an admin in the panel — the stored destination wins over the environment for every later run ([`../prd/app-settings.md`](../prd/app-settings.md) §6.3), which is how a shop corrects a wrong path without a redeploy. A missing binary or a missing directory is a `FAILED` run with the reason recorded ([`../spec/close.md`](../spec/close.md) §6), never a silent success.

## 4. Network

- The app publishes **host port 8089** by default (`compose.yaml` publishes `${APP_PORT:-8089}:8000`); staff open `http://<host>:8089`. A host where 8089 is already taken exports `APP_PORT` (e.g. `export APP_PORT=8090`) in the shell that runs compose, and every URL in these runbooks takes that port instead.
- MySQL publishes **no host port** and is reachable only from `app` over the compose network.
- HTTP only. The cookie is `HttpOnly`, `SameSite=Lax`, **not** `Secure`; if TLS ever arrives, those two settings move together (cookie flag and origin) and [ADR 0027](../adr/0027-plain-http-on-shop-lan.md) is superseded.
- The app is never port-forwarded, tunnelled or given a public name.

## 5. Image build

One multi-stage build, reproducible from a clean checkout:

1. `web/`: `npm ci` and `vite build` — the SPA is compiled in the image build, never at runtime.
2. Python stage: dependencies from `uv.lock`, then `collectstatic`.
3. The image is tagged with a version, and **the compose file pins that tag** — that pin is what makes rollback possible ([ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md)).

The close report PDF is rendered in the app image, so the renderer's native libraries are part of it: WeasyPrint needs the pango/cairo family (`libpango-1.0-0`, `libpangoft2-1.0-0`, `libcairo2`, `libgdk-pixbuf-2.0-0`, `libharfbuzz0b`, `libffi8`, `fonts-dejavu-core`) in the runtime stage ([ADR 0008](../adr/0008-close-report-pdf.md)). WeasyPrint itself is pinned by `uv.lock` (70.0); the system packages are pinned through the image's base tag, and the run stage installs those distributions' versions rather than a floating meta-package. They are not optional: without them `/api/close/{session}/report.pdf` fails with `500 pdf_render_failed`. Pinning both layers is what keeps a report regenerated years later identical to the one the shop filed, so a rebuild must not float the font or layout stack.

**The image serves with gunicorn — three sync workers, WhiteNoise for static files, never `runserver`** ([ADR 0034](../adr/0034-gunicorn-serves-the-shop.md)). `gunicorn` is a runtime dependency pinned by `uv.lock`; the worker count is the shop host's core count with one spare, and a hung request is timed out rather than left holding a worker. The container's start path runs `collectstatic` and then `exec`s gunicorn, and a failed `collectstatic` stops the container instead of serving without its static files. **It does not migrate.** A restart must never change the schema, and an upgrade's `up -d` must not apply a migration before the dump that guards it — migrations are an explicit step of a first start (§6), a deploy and an upgrade ([ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md) §3, §7 below).

**How the image gets onto the shop host — it is built or carried, never pulled.** There is no registry on a shop LAN ([ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md) §4), so `docker compose up -d` on a host that has never seen the image cannot fetch one; `pull_policy: never` on the `app` service makes that say `No such image` rather than Docker Hub's "pull access denied, you may need docker login", which sends an operator hunting for a password that does not exist. Two ways to satisfy it:

*Built on the host.* A source checkout on the machine with `.env` beside `compose.yaml`, then `docker compose build` (or plain `up -d`, which builds when the image is missing). The build runs `npm ci` and `uv sync`, so it needs the internet; `compose.yaml`'s header says the same.

*Carried from the machine that built it.* The shop host then needs neither the source nor an uplink:

```sh
# on the build machine, in the source tree
docker compose build
docker save eixnpos/app:0.1.0 mysql:8.4.13 | gzip > eixnpos-0.1.0-images.tar.gz
sha256sum eixnpos-0.1.0-images.tar.gz          # carry this line with the file

# on the shop host, in the deployment directory (compose.yaml + .env, nothing else)
docker load -i eixnpos-0.1.0-images.tar.gz
docker image inspect eixnpos/app:0.1.0 mysql:8.4.13 >/dev/null && echo "images ready"
docker compose up -d
```

**Carry both images.** The database image is pulled from Docker Hub unless it is already on the host, and a shop host with no uplink cannot pull it — `mysql:8.4.13` travelling in the same archive is what makes the carry path work offline. The tag is the rollback ([ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md) §4): a new version travels as a new archive and the old tag stays on the host.

Build-time guards that belong to the build, not to review:

- a check that no built HTML, CSS or JS contains an `http(s)://` reference, so a reintroduced CDN fails the build. It runs as the last step of `npm run build` (`web/scripts/check-external-urls.mjs`), and it holds three things harmless that are not references to an origin: XML namespace identifiers (`http://www.w3.org/2000/svg` and friends, which React emits and no browser fetches), an origin on the machine itself (`localhost`), and the documentation links a bundled dependency prints inside an error message. Every other URL fails, including the icon services the template used to call;
- the CSP from [`../base.md`](../base.md) "Theme" served on every HTML response.
- the image asserts the two committed reference-data files the currency and timezone lists read (`src/eixnpos/apps/app_settings/data/currencies.json` and `timezones.json`) are in the build, so an image built without them fails at build time. Without the assertion it passes every start-up check and then answers the close report — and the localisation tab — with a `500 pdf_render_failed`, because the report resolves the currency symbol from that file (found on a live install, after a closed day).

## 6. First start

The walkthrough from `git clone` to the Business info card is [`../../INSTALL.md`](../../INSTALL.md);
this section is the mechanism behind it.

The whole of this section is **one command** when you are in the directory that holds `compose.yaml`, `.env` and (for a build) the source tree:

```sh
scripts/first-start.sh          # build if needed → up -d → migrate → bootstrap-admin → wait healthy
```

It builds the app image when the source tree is present and stops — naming `docker load` — when the image is missing and there is nothing to build it from (§5); starts the stack and runs `migrate` as soon as the app container is **running** (deliberately not gated on the health check: a migration needs the container, not gunicorn answering, and on a slow first boot the health check can lag by minutes); runs `bootstrap-admin` only when no active admin exists, so running it a second time changes nothing; and finally waits for the app to report healthy, failing with the logs if it does not. It is a **first start only**: an upgrade never uses it (§7, [`upgrade.md`](upgrade.md) — a restart must not migrate).

By hand it is the same four steps:

```sh
cd <deployment-dir>
# the app image is built or carried in, never pulled (§5); if this line prints nothing, do one of
# the two: `docker compose build` in a source tree, or `docker load` the archive
docker image inspect eixnpos/app:0.1.0 >/dev/null || docker compose build
docker compose up -d          # starts db, waits for it, then app
docker compose exec app python manage.py migrate
docker compose exec app python manage.py bootstrap-admin   # interactive, first admin only
```

Then open `http://<host>:8089`, sign in, and complete the first-run Business Info card.

## 7. Migrations

**Migrations never run automatically** on container start. A restart must not change the schema, and a new tag must not apply migrations before its dump exists. They run as an explicit step of a deploy ([ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md)) or of the first start above.

## 8. Health, logs and the nightly dump

- `GET /healthz` returns `200 {"status":"ok","db":true,"schema":true}` when the database answers **and its migrations are applied**; `503 {"status":"error","db":true,"schema":false}` when the database answers but migrations are pending — an install that was never migrated reads **unhealthy** in `docker compose ps` instead of looking ready; and `503 {"status":"error","db":false,"schema":false}` when the database does not answer. While a restore holds the shop in maintenance mode it answers `200 {"status":"maintenance","db":<bool>}` with no `schema` key (the database is being replaced). It is registered **before** the SPA fallback, so it never returns `index.html` ([ADR 0014](../adr/0014-single-origin-deployment.md) §5).
- The compose healthcheck calls it; `docker compose ps` therefore says whether the till is usable.
- Both containers log to stdout; the compose file caps the json-file driver (`max-size`, `max-file`) so a log cannot fill the disk. To look: `docker compose logs --since 2h app`.
- No log ships anywhere in v1. The export directory and the dashboard's backup card are the only outbound records.
- **The nightly dump is a scheduler entry on the host** — cron on Linux or macOS, Task Scheduler on Windows — calling the app's backup management command ([`../spec/close.md`](../spec/close.md) §6), not something the app schedules for itself. The entry lives beside the compose file, so a rebuilt host recreates it; the app records the run and verifies the hash, and the 30-day rule in [ADR 0030](../adr/0030-dumps-live-30-days-and-leave-the-machine.md) applies to what that job writes.

  The entry, at 23:30 in the *host's* time, `-T` because a scheduler has no terminal, and the compose file named by absolute path because cron's working directory is not yours:

  ```sh
  # crontab -e for the shop account on Linux/macOS:
  30 23 * * * cd /srv/eixnpos && docker compose exec -T app python manage.py backup_database >> /srv/eixnpos/logs/backup.log 2>&1
  ```

  ```
  # Windows Task Scheduler — Create Basic Task, daily 23:30, "Start a program":
  #   Program/script:  cmd
  #   Add arguments:   /c docker compose exec -T app python manage.py backup_database >> logs\backup.log 2>&1
  #   Start in:        C:\eixnpos
  ```

  Create the `logs/` directory beside the compose file first. The command exits non-zero on a failed dump, so a cron mailer or the log's own lines are the alert, and the run row in the panel (§6.1 of the app-settings PRD) says the same thing in the UI. Prove it once by hand before trusting the clock: run the command above as the shop account, confirm a new `SUCCEEDED` row and a file in `export/`, and confirm the line lands in `logs/backup.log`. A dump is one run at a time: a nightly that starts while a manual backup is still going is refused (`409 backup_already_running`) and the refusal is written in the log, so a 23:30 entry never collides silently.

## 9. MySQL

Pinned to MySQL 8.4 LTS, `utf8mb4` with `utf8mb4_0900_ai_ci` — the collation [`../spec/users.md`](../spec/users.md) assumes for case-insensitive usernames. Timestamps are stored UTC (`USE_TZ`); the shop timezone lives in App Settings and is applied in queries and in the browser, never by the database's own zone.

## 10. Offline, verified

The till must work with the internet down ([`../base.md`](../base.md) "Theme"). Verified twice, as the base doc requires: load the production build with networking disabled and confirm every screen renders, and keep the build-time `http(s)://` check above green. Blocking the shop's uplink is a valid test and a good one.

## 12. Smoke test — prove the install before the shop uses it

An install that answers `/healthz` is not a working till. The smoke test takes a sale, takes a backup, **loads that dump back over the live database**, and closes a day — the four things a shop cannot discover are broken at 17:00 on a Friday.

Do it on a **throwaway** stack first, then again on the real one before trading, on the day of the install when the catalogue is still empty enough that its rows are obviously test rows.

```sh
# 1. a throwaway install, from the same image the shop will run
cd <deployment-dir>
docker image inspect eixnpos/app:0.1.0 >/dev/null || docker compose build   # or carry it in (§5)
docker compose up -d
docker compose exec app python manage.py migrate
docker compose exec app python manage.py bootstrap-admin      # interactive: ADMIN account

# 2. the checks — from any machine that can reach it; needs only Python 3, no packages
python3 scripts/smoke-test.py --url http://<host>:8089 --user owner

# 3. throw it away, so the real install starts clean
docker compose down
docker compose run --rm --user 0 app sh -c 'rm -rf /var/lib/mysql/*'   # see the note below
```

It asks for the password on the console (never a flag — argv lands in the process list and the shell history) and prints one line per check:

```
  PASS  health — 200 {'status': 'ok', 'db': True}
  PASS  login — ADMIN
  PASS  shop settings — MY STORE · USD
  PASS  business info — 200
  PASS  CSV preview — ready 1 to fix 0
  PASS  CSV committed — 200
  PASS  product and its layer — on hand 5.000
  PASS  backup started — eixnpos-20261216-215054.sql
  PASS  backup finished — SUCCEEDED 97968 bytes
  PASS  restore finished — SUCCEEDED maintenance off
  PASS  readable after restore — the product survived its own dump
  PASS  session opened — S-000001
  PASS  cash sale — 000001 total 3.00 change 2.00
  PASS  count entered — counted 23.00, drawer 23.00
  PASS  float kept, takings removed — 200
  PASS  register closed — S-000001 difference 0.00

16/16 passed
```

Any `FAIL` line carries the server's own sentence — read it, not the stack trace: the refusals are written for an operator (`could not run 'mysqldump'`, `restore_failed` naming the safety dump, `removal_exceeds_count`). The script exits non-zero, so a deploy script can gate on it.

What it costs: one `SMOKE`-prefixed category and product, one backup and its restore, one sale, and a closed session. It is **not** an upgrade check: the restore step replaces the database, so on a live shop an upgrade uses the short smoke in [`upgrade.md`](upgrade.md) §2 step 5 instead.

**`down -v` does not empty a bind-mounted database.** `compose.yaml` mounts `./data/mysql` (deployment §3), and `-v` only removes *named* volumes, so the second `up` finds the first install's data — and its files are owned by the container's `mysql` user, so your login may not be able to delete them either. To start genuinely clean: `docker compose down`, then empty the directory from inside a container that runs as root (the `docker run` line above, or `docker compose run --rm --user 0 app sh -c 'rm -rf /var/lib/mysql/*'`), then `up`. A fresh deployment directory is simpler still and is what a second install should use. **Do not run it against a database with real history**: the restore step replaces whatever is in it with the dump it just took. A restore is also refused while a session is open, which is why the drill runs before the day's first sale.

On Windows the command is `py scripts\smoke-test.py --url http://<host>:8089 --user owner`.

## 13. What v1 does not do

No TLS, no remote access, no automatic updates, no second host, no log aggregation, no backup-retention UI. Retention is a documented host policy ([ADR 0030](../adr/0030-dumps-live-30-days-and-leave-the-machine.md)); the app records runs and verifies the file's hash, nothing more.
