"""Copy the live leaderboard data from SQLite into MariaDB (ToolsDB).

Run on the Toolforge bastion, where both databases are reachable, AFTER
the backups in docs/mariadb-migration.md step 1 and AFTER the app has
created the (empty) MariaDB tables once (see the guide).

Usage (as the `live` tool account):
    pip install --user pymysql
    export MARIADB_URL='mysql+pymysql://<user>:<pass>@tools.db.svc.wikimedia.cloud:3306/<user>__live?charset=utf8mb4'
    python3 scripts/migrate_sqlite_to_mariadb.py --sqlite /data/project/live/leaderboard.db

    # Check an already-loaded target without copying anything:
    python3 scripts/migrate_sqlite_to_mariadb.py --sqlite <path> --verify-only

Rules the loader follows:
- Tables are loaded in foreign-key order (users, events, event_editors)
  with FOREIGN_KEY_CHECKS=0 during the load and back to 1 afterwards.
- Every row keeps its SQLite id; AUTO_INCREMENT is reset to MAX(id)+1
  per table afterwards, so the next insert cannot collide.
- Datetimes pass through as strings (SQLite stores naive UTC/BD strings;
  MariaDB DATETIME is naive too), NULLs stay NULL, and Bengali text goes
  over a utf8mb4 connection. Nothing is reformatted in Python.
- The target tables must be empty (refuses to run otherwise, unless
  --force). Any failed batch rolls back and the loader stops — it never
  skips rows silently.
- The password is read from MARIADB_URL and is never printed or logged.

Only the standard library plus pymysql is needed; the app itself is not
imported, so this runs with a bare `pip install --user pymysql`.
"""
import argparse
import os
import sqlite3
import sys
from urllib.parse import unquote, urlparse

# Column order per table. Keep in sync with backend/models.py. A column
# missing from the source file (an old database that never ran a migration)
# is filled with the default below instead of failing the load.
TABLES = {
    "users": ["id", "username", "role", "created_at"],
    "events": [
        "id", "slug", "name", "description", "start_time", "end_time",
        "target_wikis", "ranking_metric", "article_namespaces",
        "display_columns", "creator_id", "created_at",
    ],
    "event_editors": [
        "id", "event_id", "username", "added_at", "total_edits",
        "file_uploads", "bytes_added", "articles_created", "words_created",
    ],
}
TABLE_ORDER = ["users", "events", "event_editors"]
MISSING_COLUMN_DEFAULTS = {
    "ranking_metric": "total_edits",
    "article_namespaces": "0",
    "display_columns": None,
    "articles_created": 0,
    "words_created": 0,
}
BATCH_SIZE = 500


def parse_mariadb_url(url: str) -> dict:
    """Split a mysql+pymysql:// URL into pymysql.connect() kwargs."""
    if not url or not url.startswith("mysql+pymysql://"):
        raise ValueError(
            "MARIADB_URL must look like "
            "mysql+pymysql://<user>:<pass>@tools.db.svc.wikimedia.cloud:3306/<user>__live?charset=utf8mb4"
        )
    parts = urlparse(url)
    if not parts.hostname or not parts.username or not parts.path.lstrip("/"):
        raise ValueError("MARIADB_URL is missing host, user or database name")
    return {
        "host": parts.hostname,
        "port": parts.port or 3306,
        "user": unquote(parts.username),
        "password": unquote(parts.password or ""),
        "database": parts.path.lstrip("/"),
        "charset": "utf8mb4",
    }


def source_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def read_table(
    src: sqlite3.Connection, table: str
) -> tuple[list[str], list[tuple]]:
    """Read every row of a table, filling missing columns with defaults."""
    have = source_columns(src, table)
    cols = TABLES[table]
    select = ", ".join(c if c in have else f"NULL AS {c}" for c in cols)
    rows = src.execute(f"SELECT {select} FROM {table} ORDER BY id").fetchall()
    rows = [
        tuple(
            (MISSING_COLUMN_DEFAULTS[c] if v is None and c in MISSING_COLUMN_DEFAULTS and c not in have else v)
            for c, v in zip(cols, row)
        )
        for row in rows
    ]
    return cols, rows


def load_table(dst, table: str, cols: list[str], rows: list[tuple]) -> int:
    placeholders = ", ".join(["%s"] * len(cols))
    query = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
    cursor = dst.cursor()
    try:
        for start in range(0, len(rows), BATCH_SIZE):
            batch = rows[start : start + BATCH_SIZE]
            cursor.executemany(query, batch)
            dst.commit()
            print(f"  {table}: {min(start + len(batch), len(rows))}/{len(rows)} rows")
        return len(rows)
    except Exception:
        dst.rollback()
        raise


def verify_counts(src: sqlite3.Connection, dst, table: str) -> tuple[int, int]:
    expected = src.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    cursor = dst.cursor()
    cursor.execute(f"SELECT COUNT(*) FROM {table}")
    actual = cursor.fetchone()[0]
    return expected, actual


def verify(dst, src: sqlite3.Connection) -> list[str]:
    """Post-load checks. Returns a list of failure messages (empty = pass)."""
    problems = []
    cursor = dst.cursor()
    for table in TABLE_ORDER:
        expected, actual = verify_counts(src, dst, table)
        print(f"  count {table}: source={expected} target={actual}")
        if expected != actual:
            problems.append(f"{table}: source has {expected} rows, target has {actual}")
    cursor.execute(
        "SELECT COUNT(*) FROM event_editors e "
        "LEFT JOIN events ev ON e.event_id = ev.id WHERE ev.id IS NULL"
    )
    orphans = cursor.fetchone()[0]
    print(f"  orphaned event_editors rows: {orphans}")
    if orphans:
        problems.append(f"{orphans} event_editors rows reference a missing event")
    # Bengali round-trip: a non-ASCII username must come back byte-identical.
    sample = None
    for (name,) in src.execute("SELECT username FROM event_editors"):
        if any(ord(c) > 127 for c in name):
            sample = name
            break
    if sample:
        cursor.execute(
            "SELECT username FROM event_editors WHERE username = %s LIMIT 1", (sample,)
        )
        found = cursor.fetchone()
        if not found or found[0] != sample:
            problems.append(f"Bengali round-trip failed for username {sample!r}")
        else:
            print(f"  Bengali round-trip ok for username {sample!r}")
    else:
        print("  no non-ASCII username to round-trip-check (skipped)")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Copy SQLite leaderboard data into MariaDB.")
    parser.add_argument("--sqlite", default=os.environ.get("SQLITE_PATH", "leaderboard.db"),
                        help="Path to the source SQLite file (default: leaderboard.db)")
    parser.add_argument("--mariadb-url", default=os.environ.get("MARIADB_URL"),
                        help="MariaDB URL (or set MARIADB_URL env var)")
    parser.add_argument("--force", action="store_true",
                        help="Load even if the target tables are not empty")
    parser.add_argument("--verify-only", action="store_true",
                        help="Only run the verification checks, do not copy")
    args = parser.parse_args(argv)

    try:
        conn_kwargs = parse_mariadb_url(args.mariadb_url)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if not os.path.exists(args.sqlite):
        print(f"Error: SQLite file not found: {args.sqlite}", file=sys.stderr)
        return 2

    import pymysql

    src = sqlite3.connect(f"file:{os.path.abspath(args.sqlite)}?mode=ro", uri=True)
    dst = pymysql.connect(**conn_kwargs)
    try:
        cursor = dst.cursor()
        cursor.execute("SELECT VERSION()")
        print(f"MariaDB server: {cursor.fetchone()[0]}")
        cursor.execute("SELECT @@character_set_database")
        charset = cursor.fetchone()[0]
        print(f"Target database charset: {charset}")
        if charset != "utf8mb4":
            print("WARNING: target database is not utf8mb4 — Bengali text may corrupt.",
                  file=sys.stderr)

        if args.verify_only:
            problems = verify(dst, src)
        else:
            for table in TABLE_ORDER:
                cursor.execute(f"SELECT COUNT(*) FROM {table}")
                if cursor.fetchone()[0] and not args.force:
                    print(f"Error: target table {table} is not empty. "
                          f"Refusing to load (use --force to override).", file=sys.stderr)
                    return 3
            cursor.execute("SET FOREIGN_KEY_CHECKS=0")
            try:
                for table in TABLE_ORDER:
                    cols, rows = read_table(src, table)
                    print(f"Loading {table} ({len(rows)} rows)...")
                    load_table(dst, table, cols, rows)
                for table in TABLE_ORDER:
                    cursor.execute(f"SELECT COALESCE(MAX(id), 0) + 1 FROM {table}")
                    nxt = cursor.fetchone()[0]
                    cursor.execute(f"ALTER TABLE {table} AUTO_INCREMENT = {nxt}")
                    print(f"  {table}: AUTO_INCREMENT set to {nxt}")
                dst.commit()
            finally:
                cursor.execute("SET FOREIGN_KEY_CHECKS=1")
            print("Verifying...")
            problems = verify(dst, src)

        if problems:
            print("FAILED:", file=sys.stderr)
            for p in problems:
                print(f"  - {p}", file=sys.stderr)
            return 1
        print("OK: all checks passed.")
        return 0
    finally:
        dst.close()
        src.close()


if __name__ == "__main__":
    raise SystemExit(main())
