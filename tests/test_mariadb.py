"""Tests for the MariaDB (ToolsDB) support and the SQLite -> MariaDB loader.

Run from the repo root with the project venv:
    .venv/bin/python -m unittest discover -s tests -v

No MariaDB server is needed: the DDL is checked by compiling it with the
MySQL dialect, and the loader is exercised against a fake pymysql
connection backed by a second SQLite file.
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402
from sqlalchemy.dialects import mysql  # noqa: E402

from backend import models  # noqa: E402
from backend.database import create_engine_for_url  # noqa: E402
from scripts.migrate_sqlite_to_mariadb import (  # noqa: E402
    parse_mariadb_url,
    main as loader_main,
)

TMPDIR = tempfile.mkdtemp(prefix="leaderboard-mariadb-test-")


def mysql_ddl(table) -> str:
    return str(CreateTable(table).compile(dialect=mysql.dialect()))


class TestMySQLDDL(unittest.TestCase):
    def test_indexed_text_columns_are_varchar_not_text(self):
        """MariaDB cannot index a bare TEXT column; the three indexed
        usernames/slugs must render as VARCHAR(255)."""
        users = mysql_ddl(models.User.__table__)
        self.assertIn("username VARCHAR(255)", users)
        events = mysql_ddl(models.Event.__table__)
        self.assertIn("slug VARCHAR(255)", events)
        editors = mysql_ddl(models.EventEditor.__table__)
        self.assertIn("username VARCHAR(255)", editors)
        for ddl in (users, events, editors):
            self.assertNotIn("TEXT UNIQUE", ddl)
            self.assertNotIn("TEXT PRIMARY KEY", ddl)

    def test_all_tables_compile_for_mysql(self):
        for table in (models.User.__table__, models.Event.__table__,
                      models.EventEditor.__table__):
            ddl = mysql_ddl(table)
            self.assertIn("CREATE TABLE", ddl)
            self.assertIn("AUTO_INCREMENT", ddl)
            self.assertIn("PRIMARY KEY", ddl)


class TestEngineForURL(unittest.TestCase):
    def test_mysql_url_builds_pymysql_engine_with_pre_ping(self):
        engine = create_engine_for_url(
            "mysql+pymysql://u:p@tools.db.svc.wikimedia.cloud:3306/u__live?charset=utf8mb4"
        )
        self.assertEqual(engine.dialect.name, "mysql")
        self.assertEqual(engine.dialect.driver, "pymysql")
        self.assertTrue(getattr(engine.pool, "_pre_ping", False))
        engine.dispose()

    def test_sqlite_url_unchanged(self):
        engine = create_engine_for_url("sqlite:////tmp/does-not-matter.db")
        self.assertEqual(engine.dialect.name, "sqlite")
        engine.dispose()


class TestParseMariaDBURL(unittest.TestCase):
    def test_parses_url(self):
        kw = parse_mariadb_url(
            "mysql+pymysql://s12345:secret@tools.db.svc.wikimedia.cloud:3306/s12345__live?charset=utf8mb4"
        )
        self.assertEqual(kw["host"], "tools.db.svc.wikimedia.cloud")
        self.assertEqual(kw["user"], "s12345")
        self.assertEqual(kw["password"], "secret")
        self.assertEqual(kw["database"], "s12345__live")
        self.assertEqual(kw["charset"], "utf8mb4")

    def test_rejects_non_mysql_and_missing_parts(self):
        for bad in ["", "sqlite:///x.db",
                    "mysql+pymysql://tools.db.svc.wikimedia.cloud:3306/db",
                    "mysql+pymysql://u:p@host:3306/"]:
            with self.assertRaises(ValueError, msg=bad):
                parse_mariadb_url(bad)


class FakeCursor:
    """A pymysql-shaped cursor backed by sqlite3, for loader tests."""

    def __init__(self, conn):
        self._cur = conn.cursor()
        self._canned = None

    def execute(self, sql, params=None):
        if sql.startswith("SELECT VERSION()"):
            self._canned = [("11.4.0-MariaDB",)]
            return self
        if sql.startswith("SELECT @@character_set_database"):
            self._canned = [("utf8mb4",)]
            return self
        if sql.startswith("SET FOREIGN_KEY_CHECKS"):
            self._canned = []
            return self
        if "AUTO_INCREMENT" in sql:
            self._canned = []
            return self
        sql = sql.replace("%s", "?")
        self._canned = None
        self._cur.execute(sql, params or ())
        return self

    def executemany(self, sql, rows):
        sql = sql.replace("%s", "?")
        self._cur.executemany(sql, rows)

    def fetchone(self):
        if self._canned is not None:
            return self._canned[0] if self._canned else None
        return self._cur.fetchone()

    def fetchall(self):
        if self._canned is not None:
            return self._canned
        return self._cur.fetchall()


class FakeConnection:
    def __init__(self, path):
        self._conn = sqlite3.connect(path)
        self.commits = 0

    def cursor(self):
        return FakeCursor(self._conn)

    def commit(self):
        self.commits += 1
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


class FakePyMySQL:
    """Stand-in for the pymysql module; connect() returns a FakeConnection."""

    target_path = None

    @classmethod
    def connect(cls, **kwargs):
        assert kwargs["charset"] == "utf8mb4"
        assert kwargs["database"] == "s12345__live"
        return FakeConnection(cls.target_path)


def _build_source_db(path, with_new_columns=True):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR, role VARCHAR, created_at DATETIME)"
    )
    conn.execute(
        "CREATE TABLE events (id INTEGER PRIMARY KEY, slug VARCHAR, name VARCHAR, "
        "description VARCHAR, start_time DATETIME, end_time DATETIME, target_wikis VARCHAR, "
        "ranking_metric VARCHAR, article_namespaces VARCHAR"
        + (", display_columns VARCHAR" if with_new_columns else "")
        + ", creator_id INTEGER, created_at DATETIME)"
    )
    conn.execute(
        "CREATE TABLE event_editors (id INTEGER PRIMARY KEY, event_id INTEGER, username VARCHAR, "
        "added_at DATETIME, total_edits INTEGER, file_uploads INTEGER, bytes_added INTEGER, "
        "articles_created INTEGER"
        + (", words_created INTEGER" if with_new_columns else "")
        + ")"
    )
    conn.execute("INSERT INTO users VALUES (1, 'Organizer', 'user', '2026-12-01 00:00:00')")
    conn.execute(
        "INSERT INTO events VALUES (1, 'wlc26', 'Wiki Loves Childhood 2026', '', "
        "'2026-12-01 00:00:00', '2026-12-31 00:00:00', 'bn.wikipedia.org', "
        "'words_created', '0'"
        + (", 'total_edits, words_created'" if with_new_columns else "")
        + ", 1, '2026-12-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO event_editors VALUES (1, 1, 'SHEIKH', '2026-12-01 00:00:00', 10, 0, 100, 2"
        + (", 500" if with_new_columns else "")
        + ")"
    )
    conn.execute(
        "INSERT INTO event_editors VALUES (2, 1, 'সোহাগ সরকার', '2026-12-01 00:00:00', 5, 0, 50, 1"
        + (", 250" if with_new_columns else "")
        + ")"
    )
    conn.commit()
    conn.close()


def _build_empty_target_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(255), role VARCHAR, created_at DATETIME)"
    )
    conn.execute(
        "CREATE TABLE events (id INTEGER PRIMARY KEY, slug VARCHAR(255), name VARCHAR, "
        "description VARCHAR, start_time DATETIME, end_time DATETIME, target_wikis VARCHAR, "
        "ranking_metric VARCHAR, article_namespaces VARCHAR, display_columns VARCHAR, "
        "creator_id INTEGER, created_at DATETIME)"
    )
    conn.execute(
        "CREATE TABLE event_editors (id INTEGER PRIMARY KEY, event_id INTEGER, username VARCHAR(255), "
        "added_at DATETIME, total_edits INTEGER, file_uploads INTEGER, bytes_added INTEGER, "
        "articles_created INTEGER, words_created INTEGER)"
    )
    conn.commit()
    conn.close()


class TestLoader(unittest.TestCase):
    def setUp(self):
        self.src = os.path.join(TMPDIR, "src.db")
        self.dst = os.path.join(TMPDIR, "dst.db")
        for p in (self.src, self.dst):
            if os.path.exists(p):
                os.remove(p)
        _build_source_db(self.src)
        _build_empty_target_db(self.dst)
        FakePyMySQL.target_path = self.dst
        sys.modules["pymysql"] = FakePyMySQL

    def tearDown(self):
        sys.modules.pop("pymysql", None)

    def _run_loader(self, extra=None):
        argv = [
            "--sqlite", self.src,
            "--mariadb-url",
            "mysql+pymysql://s12345:secret@tools.db.svc.wikimedia.cloud:3306/s12345__live?charset=utf8mb4",
        ] + (extra or [])
        return loader_main(argv)

    def test_copies_all_rows_preserving_ids_and_bengali(self):
        self.assertEqual(self._run_loader(), 0)
        conn = sqlite3.connect(self.dst)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM event_editors").fetchone()[0], 2)
        row = conn.execute(
            "SELECT total_edits, articles_created, words_created FROM event_editors WHERE id = 1"
        ).fetchone()
        self.assertEqual(row, (10, 2, 500))
        name = conn.execute(
            "SELECT username FROM event_editors WHERE id = 2"
        ).fetchone()[0]
        self.assertEqual(name, "সোহাগ সরকার")
        conn.close()

    def test_verify_only_passes_after_load(self):
        self.assertEqual(self._run_loader(), 0)
        self.assertEqual(self._run_loader(["--verify-only"]), 0)

    def test_refuses_non_empty_target(self):
        self.assertEqual(self._run_loader(), 0)
        self.assertEqual(self._run_loader(), 3)  # second run: tables not empty

    def test_old_source_without_new_columns_gets_defaults(self):
        os.remove(self.src)
        _build_source_db(self.src, with_new_columns=False)
        self.assertEqual(self._run_loader(), 0)
        conn = sqlite3.connect(self.dst)
        row = conn.execute(
            "SELECT ranking_metric, article_namespaces, display_columns "
            "FROM events WHERE id = 1"
        ).fetchone()
        self.assertEqual(row, ("words_created", "0", None))
        # articles_created exists in this old source (v3 column) so its
        # value copies over; words_created (v4) is missing -> default 0.
        row = conn.execute(
            "SELECT articles_created, words_created FROM event_editors WHERE id = 1"
        ).fetchone()
        self.assertEqual(row, (2, 0))
        conn.close()


if __name__ == "__main__":
    unittest.main()
