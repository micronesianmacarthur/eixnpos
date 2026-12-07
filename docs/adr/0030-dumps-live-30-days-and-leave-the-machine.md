# ADR 0030 — Dumps live 30 days on the host, leave the machine weekly, and are proven quarterly

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`0009-backup-runs-are-recorded.md`](0009-backup-runs-are-recorded.md), [`../prd/app-settings.md`](../prd/app-settings.md) §Deferred, [`0026-mysql-is-its-own-container.md`](0026-mysql-is-its-own-container.md)

## Context

The product already records backup runs, verifies the written file's hash and shows the state on the dashboard ([ADR 0009](0009-backup-runs-are-recorded.md)). What it does not do is keep them: retention was deferred to an operations document that did not exist, so nothing in the doc set said how long a dump survives, where else a copy goes, or whether any of them has ever been loaded.

Three shapes were live: thirty days on the host with a weekly off-box copy and a quarterly drill, a week on the host with no drill, or ninety days on the host with automatic pruning and still no copy outside the machine.

## Decision

1. **Dumps stay on the host for 30 days**: the nightly dump, plus one taken before every upgrade.
2. **A pre-upgrade dump is never pruned automatically.** It is the rollback ([ADR 0029](0029-upgrades-are-manual-dump-first.md)); pruning applies to the nightly series only.
3. **The owner copies the newest dump off the machine once a week** — a USB stick kept away from the shop, or a cloud folder. This is the owner's task, named in the runbook, because it is the one copy that survives the host dying, being stolen or a fire.
4. **Once a quarter, the newest dump is restored into a scratch database and checked against the live one**: the number of sales, the number of products, and the most recent close record. The date, the dump used and the result go in the drill log in [`../ops/restore.md`](../ops/restore.md).
5. **A failed drill blocks the next upgrade** until it passes. A dump that does not load is not a backup, and discovering that during a restore is the worst possible time.

## Consequences

- **Disk use is bounded** by thirty days of nightly dumps plus the small number of upgrade dumps, and the upgrade dump survives the rule that would delete it.
- **The off-box copy is a human habit, not a feature.** The document says so plainly; a shop with one person must not discover this gap at the wrong moment.
- **The drill is three counts and a line of text**, which is the cheapest form of the only evidence that matters. It also exercises the restore procedure itself, so the runbook is tested by the act of following it.
- A failed drill becomes a **release blocker** rather than a warning, because the alternative is shipping changes onto a database whose only recovery path is broken.
