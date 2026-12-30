# Installing the shop's till

One walkthrough for the person who installs the till on the shop's host: from `git clone` to the
first-run **Business info** card. The runbooks are the source of truth —
[`docs/ops/deployment.md`](docs/ops/deployment.md) owns the install, the image, the nightly dump and
the smoke test, and [`docs/ops/cutover.md`](docs/ops/cutover.md) §2 owns the days before go-live.
This page is the order to do the steps in and the commands to type; where a step needs detail it
points at the section that owns it instead of repeating it.

Two placeholders are used throughout:

- `<deployment-dir>` — the directory the shop's login account owns, holding the compose file and
  the data. `/srv/eixnpos` on Linux or macOS, `C:\eixnpos` on Windows
  ([`deployment.md`](docs/ops/deployment.md) §3).
- `<host>` — the host's fixed IP address, the one every client bookmarks.

## 1. What you need

- **Docker.** Docker Desktop on Windows 10/11 or macOS, or Docker Engine with the Compose plugin on
  Linux ([`deployment.md`](docs/ops/deployment.md) §2). The host OS does not otherwise matter: the
  images are Linux images.
- **git**, to get the code onto the host.
- **An internet connection** for the clone and the image build — the build runs `npm ci` and
  `uv sync` and pulls the base images ([`deployment.md`](docs/ops/deployment.md) §5). After that
  the till needs no uplink; it is built to work with the internet down.
- **A fixed IP, or a DHCP reservation** for the host. Every client's bookmark points at
  `http://<host>:8089`, and an address that moves is a support call.
- **Host port 8089 free.** If something else on the host already uses it, export `APP_PORT` in the
  shell that runs compose — `export APP_PORT=8090` — and use that port everywhere below
  ([`deployment.md`](docs/ops/deployment.md) §4). It is a shell variable, not a `.env` key.
- **A deployment directory** the shop's login account owns, with room for the database and the
  dumps ([`deployment.md`](docs/ops/deployment.md) §2, §3).

## 2. Get the code

```sh
git clone <repo-url> <deployment-dir>
cd <deployment-dir>
```

Everything the install needs is at the top of the checkout: `compose.yaml` (the two services),
`Dockerfile` (the image), `.env.example` (the six values, with comments) and `scripts/` (the first
start and the smoke test). The rest of `docs/` is documentation, not part of the running install.

## 3. Make `.env`

```sh
cp .env.example .env
chmod 600 .env
```

`.env` is the one file on the host that holds a secret: it is readable by the shop's login account
only, gitignored, never committed and never baked into the image
([ADR 0028](docs/adr/0028-one-env-file-holds-the-secrets.md)). Fill in the six values:

```
DB_NAME=eixnpos
DB_USER=eixnpos
DB_PASSWORD=<the output of: openssl rand -base64 24>
DJANGO_SECRET_KEY=<the output of: python3 -c "import secrets; print(secrets.token_urlsafe(48))">
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=<host-ip>,localhost
```

`<host-ip>` is the address staff browse to, and `localhost` covers work on the host itself. No port
goes in `DJANGO_ALLOWED_HOSTS` ([`.env.example`](.env.example)). Generate the two secrets rather
than inventing them — the app **refuses to start** without `DB_PASSWORD` or `DJANGO_SECRET_KEY`, and
the image carries no default for either.

Keep a sealed copy of these values off the host — a password manager entry, or a printed sheet in
the shop. `.env` is not in the database dump and cannot be recovered from the data
([ADR 0028](docs/adr/0028-one-env-file-holds-the-secrets.md) §4).

For the detail on what each value does and how rotation works, see
[`deployment.md`](docs/ops/deployment.md) §3.

## 4. Start it

In the deployment directory, with `.env` filled in:

```sh
scripts/first-start.sh
```

It builds the image when there is a source tree to build from (or stops, naming `docker load`, when
there is not), runs `docker compose up -d`, applies the migrations, runs `bootstrap-admin` when no
active admin exists, and waits for the app to report healthy — then prints the port it published.
It is safe to run again: an image already on the host is not rebuilt, migrations answer "No
migrations to apply", and an existing admin is left alone. It is a **first start only**; an upgrade
never uses it ([`deployment.md`](docs/ops/deployment.md) §7,
[`upgrade.md`](docs/ops/upgrade.md)).

By hand, the same steps one at a time:

```sh
docker compose build                    # or `docker load -i <archive>`, see below
docker compose up -d                    # starts db, waits for it, then app
docker compose exec app python manage.py migrate
docker compose exec app python manage.py bootstrap-admin
docker compose ps                       # app should be (healthy)
curl http://<host>:8089/healthz         # {"status":"ok","db":true,"schema":true}
```

`bootstrap-admin` is interactive: it asks for a username, a display name, the password twice and a
PIN (4–6 digits). It refuses to run when an active admin already exists, and no admin credential is
ever read from the environment ([`users.md`](docs/prd/users.md) §6.1). If `ps` shows the app
unhealthy, `/healthz` says why: `503` with `"schema":false` means migrations are pending.

If you exported `APP_PORT`, that is the port in the `curl` line and in every URL below.

**Carrying the images to a host with no uplink.** The app image is built or carried, never pulled
([ADR 0029](docs/adr/0029-upgrades-are-manual-dump-first.md) §4). On the machine that built it, save
both images into one archive, carry the archive, then load it in the deployment directory before
`up -d`:

```sh
# on the build machine
docker save eixnpos/app:0.1.0 mysql:8.4.13 | gzip > eixnpos-0.1.0-images.tar.gz

# on the shop host, in <deployment-dir>
docker load -i eixnpos-0.1.0-images.tar.gz
```

The database image travels in the same archive on purpose: it cannot be pulled on a host without an
uplink. The full sequence, including the sha256 line to carry with the file, is
[`deployment.md`](docs/ops/deployment.md) §5.

## 5. Open the till and complete Business info

Browse to `http://<host>:8089` — or the `APP_PORT` you exported — and sign in with the admin account
`bootstrap-admin` created.

A first sign-in by a manager or admin shows a single **Business info** card: business name
(required), phone (required), timezone (prefilled from the browser's zone), currency (prefilled from
the locale) and a logo (optional). It is not a wizard — one card, one save — and it is skippable,
leaving a banner on the dashboard and at the top of App Settings until the fields are saved. Saving
completes onboarding ([`app-settings.md`](docs/prd/app-settings.md) §8).

Then the setup the runbook names next ([`cutover.md`](docs/ops/cutover.md) §2, steps 3 to 5):

- **Localisation** — the shop timezone and currency. They stay editable until the first session is
  posted, then freeze for everyone, because changing them afterwards would reinterpret every past
  report ([`app-settings.md`](docs/prd/app-settings.md) §2.3).
- **Tax** — the seeded `STANDARD` category at 0%, which is the rate this shop charges
  ([`app-settings.md`](docs/prd/app-settings.md) §3).
- **Denominations** — check the seeded coins and notes against the drawer actually in use, and add
  or deactivate so the close register matches what is on hand.
- **Categories** — create the ones the shop uses. They drive the products, and the opening-stock CSV
  needs each product's category by name.
- **Opening stock** — the counts enter through that CSV rather than product by product, so the
  categories have to exist first.

Where to go next is in the runbooks, not in this page:

- [`cutover.md`](docs/ops/cutover.md) §2 — the rest of Phase 1: customers with their opening
  balances, staff accounts, and training on a staging copy rather than on the live install.
- [`deployment.md`](docs/ops/deployment.md) §8 — the **nightly dump**: a scheduler entry on the host
  (cron or Task Scheduler) calling the app's backup command, proved once by hand before trusting the
  clock.
- [`deployment.md`](docs/ops/deployment.md) §12 — the **smoke test**: a sale, a backup, that dump
  loaded back and a close. Run it on a throwaway stack first, then on the real one before trading.
- [`deployment.md`](docs/ops/deployment.md) §3 — where the files are:
  `<deployment-dir>/data/mysql/` is the database, `<deployment-dir>/data/media/` holds uploaded
  media (the business logo and future product photos), `<deployment-dir>/export/` holds the dumps and
  `export/reports/accounting/01-raw/` the accountant's JSON for each closed session, and `.env` is
  the secrets — never committed, and kept off the host in a sealed copy.
