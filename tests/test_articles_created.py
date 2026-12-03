"""Tests for the optional articles-created ranking.

Run from the repo root with the project venv:
    .venv/bin/python -m unittest discover -s tests -v

The poller tests mock the MediaWiki API (no network). One test hits the
live bn.wikipedia.org API to prove ucshow=new + ucnamespace=0 really
returns only main-namespace creations; it is skipped if the network fails.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

# Point the app at a throwaway DB *before* importing backend.main, which
# creates tables on import via database.py / models.py.
TMPDIR = tempfile.mkdtemp(prefix="leaderboard-test-")
TEST_DB = os.path.join(TMPDIR, "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from worker.poller import fetch_user_stats, parse_article_namespaces  # noqa: E402
from backend import database, models  # noqa: E402
from backend.main import EventCreate, event_to_dict, normalize_ranking_fields  # noqa: E402


def _event(**overrides):
    base = {
        "start_time": datetime(2026, 12, 1, 0, 0, 0),
        "end_time": datetime(2026, 12, 3, 0, 0, 0),
        "target_wikis": "bn.wikipedia.org, commons.wikimedia.org",
        "ranking_metric": "articles_created",
        "article_namespaces": "0",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


# Per-wiki canned API data: (edits, articles, uploads, bytes)
# edits = sizediffs of the plain usercontribs call; articles = new pages.
WIKI_DATA = {
    "bn.wikipedia.org": {
        "edits": [{"sizediff": 100}, {"sizediff": -50}, {"sizediff": 200}],
        "articles": [{"title": "A"}, {"title": "B"}],
        "uploads": [{"title": "File:X.jpg"}],
    },
    "commons.wikimedia.org": {
        "edits": [{"sizediff": 10}, {"sizediff": 20}],
        "articles": [{"title": "C"}],
        "uploads": [],
    },
}


def fake_get(url, params=None, headers=None, **kwargs):
    """Route a mocked API call by wiki + query type, recording the call."""
    fake_get.calls.append((url, dict(params or {})))
    wiki = url.split("https://", 1)[1].split("/w/api.php")[0]
    data = WIKI_DATA[wiki]
    if params.get("ucshow") == "new":
        return FakeResponse({"query": {"usercontribs": data["articles"]}})
    if params.get("list") == "logevents":
        return FakeResponse({"query": {"logevents": data["uploads"]}})
    return FakeResponse({"query": {"usercontribs": data["edits"]}})


fake_get.calls = []


class TestParseArticleNamespaces(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(parse_article_namespaces("0"), [0])
        self.assertEqual(parse_article_namespaces(""), [0])
        self.assertEqual(parse_article_namespaces(None), [0])

    def test_multiple_and_dedup(self):
        self.assertEqual(parse_article_namespaces("0, 118"), [0, 118])
        self.assertEqual(parse_article_namespaces(" 0 , 0 "), [0])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            parse_article_namespaces("main")
        with self.assertRaises(ValueError):
            parse_article_namespaces("-1")


class TestFetchUserStats(unittest.TestCase):
    def setUp(self):
        fake_get.calls = []

    def test_articles_created_summed_across_wikis(self):
        """Same user on bnwiki + Commons: both projects summed into one row."""
        with patch("worker.poller.requests.get", side_effect=fake_get):
            edits, uploads, bytes_added, articles = fetch_user_stats(
                "SomeUser", _event()
            )
        # edits: 3 + 2, uploads: 1 + 0, bytes: only positive diffs (100+200+10+20)
        self.assertEqual((edits, uploads, bytes_added, articles), (5, 1, 330, 3))

        article_calls = [p for _, p in fake_get.calls if p.get("ucshow") == "new"]
        self.assertEqual(len(article_calls), 2)  # one per target wiki
        for params in article_calls:
            self.assertEqual(params["ucnamespace"], "0")
            self.assertEqual(params["ucuser"], "SomeUser")

    def test_multiple_namespaces_passed_as_pipe_list(self):
        with patch("worker.poller.requests.get", side_effect=fake_get):
            fetch_user_stats("SomeUser", _event(article_namespaces="0, 118"))
        article_calls = [p for _, p in fake_get.calls if p.get("ucshow") == "new"]
        self.assertEqual(article_calls[0]["ucnamespace"], "0|118")

    def test_total_edits_mode_makes_no_article_call(self):
        """Default (opt-in off) keeps the old polling cost and articles = 0."""
        with patch("worker.poller.requests.get", side_effect=fake_get):
            edits, uploads, bytes_added, articles = fetch_user_stats(
                "SomeUser", _event(ranking_metric="total_edits")
            )
        self.assertEqual((edits, uploads, bytes_added, articles), (5, 1, 330, 0))
        self.assertEqual(
            [p for _, p in fake_get.calls if p.get("ucshow") == "new"], []
        )


class TestRankingValidation(unittest.TestCase):
    def test_defaults(self):
        metric, namespaces = normalize_ranking_fields(
            EventCreate(
                slug="x", name="X",
                start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                target_wikis="bn.wikipedia.org",
            )
        )
        self.assertEqual((metric, namespaces), ("total_edits", "0"))

    def test_articles_created_accepted(self):
        metric, namespaces = normalize_ranking_fields(
            EventCreate(
                slug="x", name="X",
                start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                target_wikis="bn.wikipedia.org",
                ranking_metric="articles_created", article_namespaces="0, 118",
            )
        )
        self.assertEqual((metric, namespaces), ("articles_created", "0, 118"))

    def test_bad_metric_rejected(self):
        with self.assertRaises(Exception) as ctx:
            normalize_ranking_fields(
                EventCreate(
                    slug="x", name="X",
                    start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                    target_wikis="bn.wikipedia.org", ranking_metric="bytes",
                )
            )
        self.assertEqual(ctx.exception.status_code, 400)

    def test_bad_namespaces_rejected(self):
        with self.assertRaises(Exception) as ctx:
            normalize_ranking_fields(
                EventCreate(
                    slug="x", name="X",
                    start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                    target_wikis="bn.wikipedia.org",
                    ranking_metric="articles_created", article_namespaces="main",
                )
            )
        self.assertEqual(ctx.exception.status_code, 400)


class TestLiveStatsOrdering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        models.Base.metadata.create_all(bind=database.engine)
        db = database.SessionLocal()
        user = models.User(username="Organizer", role="user")
        db.add(user)
        db.commit()
        cls.user_id = user.id
        db.close()

    def _seed_event(self, slug, ranking_metric, rows):
        db = database.SessionLocal()
        event = models.Event(
            slug=slug, name=slug, description="",
            start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 3),
            target_wikis="bn.wikipedia.org",
            ranking_metric=ranking_metric, article_namespaces="0",
            creator_id=self.user_id,
        )
        db.add(event)
        db.commit()
        for username, edits, articles in rows:
            db.add(models.EventEditor(
                event_id=event.id, username=username,
                total_edits=edits, file_uploads=0, bytes_added=0,
                articles_created=articles,
            ))
        db.commit()
        db.close()

    def test_articles_created_ordering_with_total_edits_tiebreak(self):
        from fastapi.testclient import TestClient
        from backend.main import app

        self._seed_event("art-event", "articles_created", [
            ("Alice", 20, 5),
            ("Bob", 3, 9),
            ("Carol", 10, 9),
        ])
        with TestClient(app) as client:
            res = client.get("/api/events/art-event/live-stats")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["event"]["ranking_metric"], "articles_created")
        self.assertEqual(data["event"]["article_namespaces"], "0")
        self.assertEqual(data["global_stats"]["total_articles_created"], 23)
        # Carol and Bob tie on 9 articles; Carol wins on total edits.
        self.assertEqual(
            [e["username"] for e in data["leaderboard"]],
            ["Carol", "Bob", "Alice"],
        )
        self.assertEqual(data["leaderboard"][0]["articles_created"], 9)

    def test_total_edits_ordering_unchanged(self):
        from fastapi.testclient import TestClient
        from backend.main import app

        self._seed_event("edit-event", "total_edits", [
            ("Alice", 20, 5),
            ("Bob", 3, 9),
            ("Carol", 10, 9),
        ])
        with TestClient(app) as client:
            res = client.get("/api/events/edit-event/live-stats")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            [e["username"] for e in res.json()["leaderboard"]],
            ["Alice", "Carol", "Bob"],
        )

    def test_event_defaults(self):
        db = database.SessionLocal()
        event = models.Event(
            slug="default-event", name="Default",
            start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 3),
            target_wikis="bn.wikipedia.org", creator_id=self.user_id,
        )
        db.add(event)
        db.commit()
        db.refresh(event)
        out = event_to_dict(event)
        db.close()
        self.assertEqual(out["ranking_metric"], "total_edits")
        self.assertEqual(out["article_namespaces"], "0")


class TestLegacyDatabaseStartup(unittest.TestCase):
    """Regression test: an old DB without the new columns must still load.

    Before the startup auto-migration, /api/events returned 500
    ("no such column: events.ranking_metric") on such a DB and the event
    list showed empty. Starting the app must add the missing columns and
    return the old events with the defaults.
    """

    def test_old_database_loads_with_defaults(self):
        db_path = os.path.join(TMPDIR, "legacy-startup.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR UNIQUE, role VARCHAR, created_at DATETIME)")
        conn.execute("INSERT INTO users VALUES (1, 'MdsShakil', 'superadmin', '2026-01-01')")
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, slug VARCHAR UNIQUE, name VARCHAR, description VARCHAR, start_time DATETIME, end_time DATETIME, target_wikis VARCHAR, creator_id INTEGER, created_at DATETIME)")
        conn.execute("INSERT INTO events VALUES (1, 'dhaka-2026', 'Dhaka Edit-a-thon 2026', '', '2026-12-01 00:00:00', '2026-12-03 00:00:00', 'bn.wikipedia.org', 1, '2026-11-01')")
        conn.execute("CREATE TABLE event_editors (id INTEGER PRIMARY KEY, event_id INTEGER, username VARCHAR, added_at DATETIME, total_edits INTEGER DEFAULT 0, file_uploads INTEGER DEFAULT 0, bytes_added INTEGER DEFAULT 0)")
        conn.execute("INSERT INTO event_editors VALUES (1, 1, 'Alice', '2026-12-01', 42, 3, 1000)")
        conn.commit()
        conn.close()

        code = (
            "from fastapi.testclient import TestClient\n"
            "from backend.main import app\n"
            "with TestClient(app) as c:\n"
            "    events = c.get('/api/events')\n"
            "    assert events.status_code == 200, events.text\n"
            "    assert len(events.json()) == 1\n"
            "    assert events.json()[0]['slug'] == 'dhaka-2026'\n"
            "    assert events.json()[0]['ranking_metric'] == 'total_edits'\n"
            "    stats = c.get('/api/events/dhaka-2026/live-stats')\n"
            "    assert stats.status_code == 200, stats.text\n"
            "    assert stats.json()['global_stats']['total_articles_created'] == 0\n"
            "    assert stats.json()['leaderboard'][0]['username'] == 'Alice'\n"
            "print('legacy startup OK')\n"
        )
        env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_path}")
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestMigrateV3(unittest.TestCase):
    def test_adds_columns_and_is_idempotent(self):
        db_path = os.path.join(TMPDIR, "legacy.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, slug VARCHAR)")
        conn.execute("CREATE TABLE event_editors (id INTEGER PRIMARY KEY, username VARCHAR)")
        conn.commit()
        conn.close()

        env = dict(os.environ, LEADERBOARD_DB=db_path)
        for _ in range(2):  # second run must not fail on duplicate columns
            result = subprocess.run(
                [sys.executable, "migrate_v3.py"], cwd=os.path.dirname(
                    os.path.dirname(os.path.abspath(__file__))),
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

        conn = sqlite3.connect(db_path)
        events_cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        editors_cols = {r[1] for r in conn.execute("PRAGMA table_info(event_editors)")}
        conn.close()
        self.assertIn("ranking_metric", events_cols)
        self.assertIn("article_namespaces", events_cols)
        self.assertIn("articles_created", editors_cols)


class TestLiveApiSmoke(unittest.TestCase):
    def test_ucshow_new_ns0_returns_only_new_main_namespace_pages(self):
        """Live check: every returned contrib is a new page in namespace 0."""
        import requests

        try:
            res = requests.get(
                "https://bn.wikipedia.org/w/api.php",
                params={
                    "action": "query", "format": "json", "list": "usercontribs",
                    "ucuser": "MdsShakil",
                    "ucstart": "2026-12-03T00:00:00Z", "ucend": "2026-01-01T00:00:00Z",
                    "ucdir": "older", "uclimit": 5,
                    "ucprop": "ids|title|timestamp|flags",
                    "ucshow": "new", "ucnamespace": 0,
                },
                headers={"User-Agent": "WikimediaLiveLeaderboard/2.0 test"},
                timeout=20,
            )
            res.raise_for_status()
        except Exception as e:  # noqa: BLE001 - network may be unavailable
            self.skipTest(f"live API unavailable: {e}")
        contribs = res.json()["query"]["usercontribs"]
        self.assertTrue(contribs, "expected at least one new article")
        for contrib in contribs:
            self.assertEqual(contrib["ns"], 0)
            self.assertIn("new", contrib)


if __name__ == "__main__":
    unittest.main()
