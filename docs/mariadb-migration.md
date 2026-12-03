# SQLite → MariaDB (ToolsDB) migration

**Status:** code ready (this branch); data not yet migrated.
**Target:** MariaDB on Toolforge ToolsDB (`tools.db.svc.wikimedia.cloud`).

## Why

The leaderboard runs on a single SQLite file on an NFS mount. That is the
same setup that corrupted Feather's database on 26 Nov 2026 (a half-written
page left one table's writes failing for five days before anyone noticed).
MariaDB removes the single-file failure mode, handles concurrent writers,
and gives us `mariadb-dump` backups that can be verified by loading them.
The app code already works with both backends — `DATABASE_URL` picks the
database — so the migration is: back up, copy the data, flip one variable.

## Step 0 — Find the live database file

On the bastion, as the tool account:

```bash
ssh login.toolforge.org
become live
find /data/project/live -maxdepth 3 -name "*.db" -exec ls -lh {} \;
```

Note the path (it will be called `DB` below) and its size.

## Step 1 — Two backups (do this first, before anything else)

Do **not** copy the live file with plain `cp` while the webservice is
writing to it — you can get a torn copy. Use SQLite's own `.backup`
command, which makes a consistent snapshot of a live database, and verify
every backup before trusting it.

```bash
become live
mkdir -p ~/backups
sqlite3 DB ".backup ~/backups/leaderboard-2026-12-03-a.db"
sqlite3 DB ".backup ~/backups/leaderboard-2026-12-03-b.db"

# Verify both: integrity must print "ok", counts must match the live file
for f in ~/backups/leaderboard-2026-12-03-a.db ~/backups/leaderboard-2026-12-03-b.db; do
  echo "== $f =="
  sqlite3 "$f" "PRAGMA integrity_check;"
  sqlite3 "$f" "SELECT 'users', COUNT(*) FROM users UNION ALL SELECT 'events', COUNT(*) FROM events UNION ALL SELECT 'event_editors', COUNT(*) FROM event_editors;"
  sha256sum "$f"
done
ls -lh ~/backups/
```

Keep both backups for **at least two weeks** after a successful cutover.
If you can, also download one of them off Toolforge (e.g. `scp` to your
own machine) so a copy exists outside the tool account.

## Step 2 — Create the empty MariaDB database

The credential user (looks like `s12345`) is in `~/replica.my.cnf` on the
bastion — it is **not** the tool name. The database must be named
`<credentialUser>__live`.

```bash
become live
mariadb --defaults-file=$HOME/replica.my.cnf -h tools.db.svc.wikimedia.cloud
```

```sql
CREATE DATABASE sXXXXX__live CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
SELECT VERSION();
SHOW GRANTS FOR CURRENT_USER();
```

`utf8mb4` is required — Bengali usernames and titles are multi-byte and
`utf8` (3-byte) or `latin1` would corrupt them. Record the server version.

## Step 3 — Deploy the MariaDB-ready code (still on SQLite)

Merge and deploy this branch exactly like any other deploy (build from
`master`, restart the webservice). The code works with both backends, so
the live site keeps running on SQLite while you prepare. Confirm the site
still works before going on.

## Step 4 — Create the empty tables in MariaDB

On the bastion, from the repo checkout, with the app's dependencies
installed (`pip install --user -r requirements.txt` if needed):

```bash
become live
cd ~/src   # the repo checkout on the bastion
DATABASE_URL='mysql+pymysql://<user>:<pass>@tools.db.svc.wikimedia.cloud:3306/<user>__live?charset=utf8mb4' \
  python3 -c "from backend import models, database; models.Base.metadata.create_all(bind=database.engine)"
```

This creates `users`, `events` and `event_editors` (empty). It does not
touch the SQLite file.

## Step 5 — Freeze writes and take a final backup

```bash
toolforge webservice stop
toolforge jobs flush   # stops the poller so nothing writes during the load
sqlite3 DB ".backup ~/backups/leaderboard-2026-12-03-final.db"
sqlite3 ~/backups/leaderboard-2026-12-03-final.db "PRAGMA integrity_check;"
```

Load from the **final** backup, not from the live file — the live file is
frozen now, but the backup is the verified-clean source.

## Step 6 — Load the data

```bash
become live
pip install --user pymysql
export MARIADB_URL='mysql+pymysql://<user>:<pass>@tools.db.svc.wikimedia.cloud:3306/<user>__live?charset=utf8mb4'
python3 scripts/migrate_sqlite_to_mariadb.py --sqlite ~/backups/leaderboard-2026-12-03-final.db
```

The loader copies `users`, then `events`, then `event_editors`, keeping
every row's id, then resets each table's `AUTO_INCREMENT` and checks:
row counts per table, no orphaned `event_editors` rows, and a Bengali
username round-trip. If any check fails it prints `FAILED` — stop there
and do not flip the app over. Re-running the loader against the same
target refuses to run while tables are non-empty; use `--verify-only` to
re-run just the checks.

## Step 7 — Flip the app to MariaDB

```bash
become live
toolforge envvars create DATABASE_URL
# paste the same mysql+pymysql:// URL when prompted (the prompt is hidden)
toolforge webservice buildservice restart --mount=none
toolforge jobs load jobs.yaml
```

Notes:

- `--mount=none`, not `--mount=all`: the app no longer needs the tool
  home mounted for its database. (The old restart used `--mount all`
  because the SQLite file lived there.)
- The poller job inherits the tool's envvars, so it picks up
  `DATABASE_URL` too. Watch one poller cycle in the logs to confirm.
- Restarting is required after setting an envvar — a running webservice
  does not pick it up on its own.

## Step 8 — Smoke-test live (do not skip)

- Open the home page and an event board; the numbers must match the
  SQLite-era totals (compare with the counts from step 1).
- Open an event's edit page and add a test editor; its stats must appear.
- Wait for one poller cycle (5 minutes) and confirm the numbers move.
- Check `toolforge webservice logs` for database errors.

## Step 9 — Monitor, then tidy up

- Watch the logs and the ToolsDB connection count for 24–48 hours.
- Keep the SQLite file and all backups for at least two weeks. Do not
  delete anything until the board has run cleanly on MariaDB for that long.

## Rollback

Rollback is a configuration flip, not a data migration back:

```bash
become live
toolforge webservice stop
toolforge envvars delete DATABASE_URL
toolforge webservice buildservice restart --mount all
toolforge jobs load jobs.yaml
```

The app falls back to the SQLite file, which is untouched since step 5.
Accept that any writes made to MariaDB after cutover (new editors, new
events) exist only in MariaDB and would need a reverse load to recover —
which is why the rollback decision, if needed, should be made quickly.

## What changed in the code (this branch)

- `requirements.txt`: `pymysql` (the MariaDB driver).
- `backend/database.py`: `DATABASE_URL` now builds a MariaDB engine
  (small pool, `pool_pre_ping`) when the URL starts with `mysql`, and the
  SQLite path is unchanged. No code reads the password from anywhere
  except the environment.
- `backend/models.py`: every `String` column now has a length (or is
  `Text`). SQLAlchemy's MySQL dialect refuses to compile a bare
  `String()` — it renders `VARCHAR` without a length and fails — so
  `create_all` would have failed on MariaDB for every text column, not
  just the indexed ones. Indexed columns (`users.username`,
  `events.slug`, `event_editors.username`) are `String(255)`; short
  values (`role`, `ranking_metric`, `article_namespaces`) get small
  lengths; free text (`description`, `target_wikis`, `display_columns`)
  is `Text`, which MariaDB accepts unindexed.
- `scripts/migrate_sqlite_to_mariadb.py`: the loader (see its docstring).
- Nothing else in the app's queries is SQLite-specific: SQLAlchemy
  generates the SQL, and the app uses no raw `PRAGMA` / `COLLATE NOCASE`
  / `INSERT OR IGNORE` / `ON CONFLICT` statements.
