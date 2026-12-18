# Upgrade runbook

One procedure for moving the shop to a new `app` image tag, and one for coming back. The rules are [ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md): upgrades are manual, they happen at closing time, and the **first step is a dump**. Two facts make the order matter: migrations are forward-only, and **the container does not migrate on start** ([`deployment.md`](deployment.md) §7, [ADR 0034](../adr/0034-gunicorn-serves-the-shop.md) §6) — `migrate` is a step you take, after the dump, and you can stop before it.

Behind every rollout there is a `migrate` that cannot be undone by starting the old image. The dump is what turns that into a recoverable decision.

## 1. Before you start

- **Closing time, an empty shop.** Nobody rung a sale since the last one was served, and no register session is open — an open session is refused by a restore anyway ([`restore.md`](restore.md) §3).
- The **new image on the host**, under its own tag — built there or carried in ([`deployment.md`](deployment.md) §5). The **previous tag is still there** (`docker image ls eixnpos/app`); that is the way back.
- The last **restore drill passed** ([`restore.md`](restore.md) §2). A failed drill blocks the upgrade until it passes.
- `.env` is untouched: a release never changes a secret.

## 2. The sequence

1. **Dump.** Panel **Back up now**, or the command below. Then confirm the row is `SUCCEEDED` and the file is in `export/` with a real size — and copy it off the machine (the dump on the same disk is not a backup, [ADR 0030](../adr/0030-dumps-live-30-days-and-leave-the-machine.md)).

   ```sh
   docker compose exec -T app python manage.py backup_database
   ```

2. **Pin the new tag.** Edit `compose.yaml`: `image: eixnpos/app:<new>`. Change nothing else.

3. **Start the new image.**

   ```sh
   docker compose up -d app
   ```

   The container runs `collectstatic` and serves — it does **not** migrate. The shop answers on the old schema until step 4.

4. **Migrate** — the one irreversible step.

   ```sh
   docker compose exec app python manage.py migrate
   ```

   Read the output. `No migrations to apply` is a legitimate answer for a release that changed no models.

5. **Smoke test, the short one** — [ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md) §3's: **sign in**, ring **one test sale and void it**, open the **close screen**. A release is done when those three answer. Do **not** run `scripts/smoke-test.py` here: it takes its own dump and **restores it**, which is safe on a throwaway or an empty install and wrong on a live shop with history ([`deployment.md`](deployment.md) §12).

6. Done. The session opened for the smoke sale is closed by the void; the shop trades at opening time on the new tag.

## 3. Rolling back

**If `migrate` was not run**: put the old tag back in `compose.yaml`, `docker compose up -d app`, done. Nothing in the database changed.

**If `migrate` was run**: the schema is ahead of the old code, so the old image alone is not a rollback ([ADR 0029](../adr/0029-upgrades-are-manual-dump-first.md) §5). Restore the **pre-upgrade dump** ([`restore.md`](restore.md) §3 or §4), then pin the old tag and `docker compose up -d app`. Without that dump there is no way back from a migration, which is why step 1 exists.

## 4. What an upgrade does not do

- It does not pull an image, build one, or migrate by itself ([`deployment.md`](deployment.md) §5, §7).
- It does not take the dump for you. A release without a confirmed dump is not performed.
- It does not touch `.env` or the database volume's files — the dump and the restore are the only things that write rows.

## 5. Rehearsal log

One line per rehearsal, on a **scratch install** (two tags on one host, a dump of your own), never on the shop's data.

| Date | What was rehearsed | Result | By |
| --- | --- | --- | --- |
| 2026-12-19 | Two tags on one throwaway host — `eixnpos/app:0.1.0` (the real build) and `0.1.1`, built from a scratch copy with one column-rename migration so a migration genuinely mattered. Fresh install at 0.1.0: one product, a closed sale with a $20 float, pre-upgrade dump (101,435 B). Then: pin 0.1.1 → `up -d app` → products answer **500** (old schema, no automatic migrate — §2 step 3 proven), `migrate` applies `inventory.0004`, products answer 200; rollback: restore the pre-upgrade dump, pin 0.1.0, `up -d app` → products 200, close screen 200, no open session | **Passed**, with one defect found: the restore POST answered **400 `SessionInterrupted`** although the restore had succeeded (`state: SUCCEEDED`, maintenance off, the old column back) — the admin's session was created *after* the dump and vanished with the load, so Django's session save failed after the fact. ADR 0033 §7, close §6 and `restore.md` §3 now say the route flushes the session; card filed. Also noted: `/healthz` answers 200 on an empty database (it checks the connection, not the schema), so a first start before `migrate` looks healthy | Hermes |
