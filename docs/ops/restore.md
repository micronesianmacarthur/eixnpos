# Restore runbook

Three procedures: a **drill** (restore into a scratch database, prove the dump loads), an **in-place restore from the panel** (the normal case, one click, no shell), and an **in-place restore from the command line** for when the app itself will not start. Read [ADR 0030](../adr/0030-dumps-live-30-days-and-leave-the-machine.md) for why both exist, [ADR 0033](../adr/0033-restore-runs-in-process-behind-maintenance-mode.md) for how the panel's restore runs, and [ADR 0028](../adr/0028-one-env-file-holds-the-secrets.md) for what a dump does **not** contain.

A dump is a copy of the database only. It has no `SECRET_KEY`, no database password, no compose file. Restoring onto a bare host is `.env` first, then the dump — in that order, or the app will not start and it will look like a broken backup.

## 1. Before you start

- The dump file, from `<deployment-dir>/export/` or from the off-box copy.

Every command below is the same in `cmd`, PowerShell and a POSIX shell: the file is copied into the container with `docker compose cp` and loaded with MySQL's own `SOURCE`, so nothing depends on host shell redirection.
- The `.env` for that host (from the sealed copy if the host is new).
- Shell access to the host, and Docker.
- For an in-place restore: a quiet shop. Nobody rung a sale while the database was halfway loaded.

## 2. Drill — quarterly

1. Pick the newest `.sql` in `<deployment-dir>/export/` — sort by date in the file manager, or `ls -lt` on Linux/macOS, `dir /o-d` on Windows.
2. Create a scratch database and load into it. Do not touch the live one:

   ```sh
   docker compose cp <dump>.sql db:/tmp/restore.sql
   docker compose exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "CREATE DATABASE eixnpos_drill"'
   docker compose exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" --default-character-set=utf8mb4 eixnpos_drill -e "SOURCE /tmp/restore.sql"'
   ```

3. Run the three checks in the scratch database and in the live one, and compare:

   ```sql
   SELECT COUNT(*) FROM sales_sale;
   SELECT COUNT(*) FROM inventory_product;
   SELECT number, posted_at FROM close_closerecord ORDER BY posted_at DESC LIMIT 1;
   ```

4. Drop the scratch database: `docker compose exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "DROP DATABASE eixnpos_drill"'`.
5. Write the result in the log below. A failed drill **blocks the next upgrade** until it passes.

## 3. In-place restore — from the panel (the normal case)

The app is up and the owner (or a manager with the admin's help) wants last night's data back. No shell, no compose commands.

1. **Close the trading session first.** The panel refuses to restore while one is open, and says so; closing is the till's normal end-of-day step.
2. **Expect to sign in again.** A successful restore ends your session with the load — the database that answers is not the one you signed in to.
3. **App Settings → Backups.** The dump appears in the file list with its name, size, time and SHA-256 — pick it, or upload a file if it came from off-box.
4. **Type `RESTORE`** in the confirmation. It names the file and its size, and says plainly that every record after it will be lost.
5. **The app takes a safety dump, then goes into maintenance mode.** Cashiers see "the shop is being restored" and no write is accepted; the panel polls the progress.
6. **Read the result.** A success states the verified sale count and the last sale number — the moment the shop returns to. A failure names the safety dump and leaves the shop in maintenance: §5 is the way back, and nothing retries by itself.
7. **After a success:** ring a test sale, void it, open the close screen, then take a fresh dump and copy it off the machine. The restore is not a backup.

The panel cannot help when the app is down, which is why §4 still exists.
## 4. In-place restore — from the command line (the app is down)

1. **Stop trading.** The till is closed for the duration; say so before starting.
2. Stop the app, leave the database running: `docker compose stop app`.
3. If the current database still loads, take a safety dump first and copy it aside. If it does not load, skip — there is nothing to lose.
4. Replace the database — drop and recreate, then load:

   ```sh
   docker compose cp <dump>.sql db:/tmp/restore.sql
   docker compose exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "DROP DATABASE IF EXISTS eixnpos; CREATE DATABASE eixnpos CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"'
   docker compose exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" --default-character-set=utf8mb4 eixnpos -e "SOURCE /tmp/restore.sql"'
   ```

5. Verify with the same three checks as the drill, plus `SELECT MAX(number) FROM sales_sale;`. Note the number and the date it represents — that is the moment the shop returns to.
6. Start the app: `docker compose start app`. Sign in, ring a test sale, void it, open the close screen.
7. Take a fresh dump immediately and copy it off the machine. The restore itself is not a backup.

## 5. When it goes wrong

| Symptom | Cause | Do |
| --- | --- | --- |
| `app` exits immediately, log says `SECRET_KEY` or `DB_PASSWORD` is missing | the `.env` is missing on this host | recreate it ([ADR 0028](../adr/0028-one-env-file-holds-the-secrets.md)); the dump is fine |
| counts differ between live and restored, by a little | the dump is older than expected | check the filename's timestamp against the incident; say so out loud before continuing |
| counts differ a lot, or tables are missing | a partial load — the file was truncated or the shell closed mid-pipe | reload from a different dump; never "repair" a half-loaded database |
| text arrives as `????????` | loaded without `utf8mb4` | reload with `--default-character-set=utf8mb4` |
| the dump is older than the last trading day | the off-box copy was never refreshed | data after that dump is **lost**; tell the owner plainly, then fix the weekly copy |
| the app says "the shop is being restored" but nothing is running | a failed load left the flag sticky (ADR 0033 §5) | read `/export/.restore.json`: it states the failure, the safety dump and the actor. Fix the cause, then retry from the panel — a successful restore clears the flag. If the app cannot start at all, deleting that file clears it |

## 6. Drill log

One line per drill and per real restore. The point is that the next person can see whether the procedure is being exercised.

| Date | Dump used | Result | Counts matched | By |
| --- | --- | --- | --- | --- |
| 2026-12-16 | `eixnpos-20261216-124744.sql` (drill stack, 2 products) | **first attempt FAILED**, and it was the image's fault: `app` carried `mysqldump` but not `mysql`, so the load answered `could not run 'mysql'` and the shop stayed in maintenance (exactly as ADR 0033 §5 says it must). `mysql` needed `libncurses6` too. After the Dockerfile carried both: **SUCCEEDED**, verified against the dump, maintenance cleared on retry | yes — 2 products before and after; the marker product created after the dump was gone | Hermes |
