"""Tests for the words-created metric and the show/hide column setting.

Run from the repo root with the project venv:
    .venv/bin/python -m unittest discover -s tests -v

The poller tests mock the MediaWiki API (no network). The live test at the
end cross-checks our word count against Feather's own reported word_count
for real Wiki Loves Childhood 2026 articles; it is skipped if the network
or Feather's API is unavailable, or if no unedited article is found.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

# Reuse the shared test DB setup / fake API from the articles tests.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_articles_created import _event, fake_get  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from worker.poller import fetch_user_stats, parse_display_columns  # noqa: E402
from worker.wordcount import (  # noqa: E402
    clean_wikitext,
    count_refs,
    count_words,
    is_scriptio_continua,
)
from backend import database, models  # noqa: E402
from backend.main import EventCreate, normalize_ranking_fields  # noqa: E402

TMPDIR = tempfile.mkdtemp(prefix="leaderboard-words-test-")


class TestWordCountPort(unittest.TestCase):
    """Feather's own test vectors (RIFAT712/feather-lite,
    backend/internal/wikitext/wikitext_test.go) run against the Python port.
    """

    ARTICLE = """<!-- a comment with [[File:x.jpg]] and <ref>fake</ref> -->
'''Dhaka''' is the [[capital|capital city]] of [[Bangladesh]].<ref name=a>Book, 2020</ref>
[[File:Dhaka.jpg|thumb|A view of the city]]
[[চিত্র:Local.jpg|thumb|স্থানীয় দৃশ্য]]
{{Infobox place|name=Dhaka|country=Bangladesh|1=ignored}}
== History ==
* It grew quickly.<ref>Another source</ref>
<math>x = y + 1</math>
It has many people.<ref name=a />
"""

    def test_cleaning_keeps_prose_strips_markup(self):
        cleaned = clean_wikitext(self.ARTICLE)
        for kept in ["Dhaka", "capital city", "It grew quickly", "many people"]:
            self.assertIn(kept, cleaned)
        for leaked in ["Infobox", "country", "fake", "x = y + 1"]:
            self.assertNotIn(leaked, cleaned)

    def test_refs(self):
        self.assertEqual(count_refs(self.ARTICLE), 4)
        self.assertEqual(count_refs(clean_wikitext(self.ARTICLE)), 0)

    def test_multi_script_counting(self):
        self.assertEqual(count_words("hello world"), 2)
        self.assertEqual(count_words("ঢাকা বাংলাদেশের রাজধানী"), 3)
        self.assertEqual(count_words("مرحبا بالعالم"), 2)
        self.assertEqual(count_words("ঢাকা is Bangladesh"), 3)
        self.assertEqual(count_words("ঢাকা।বাংলাদেশ"), 2)  # danda separates

    def test_templates_stripped_including_nested(self):
        self.assertEqual(count_words("{{Infobox|name=Dhaka|country=Bangladesh}}"), 0)
        self.assertEqual(count_words("{{a|{{b|deep value}}|x=y}}"), 0)

    def test_table_scaffolding_stripped(self):
        table = """{| class="wikitable" style="text-align:center"
|+ Districts of the city
|-
! scope="col" | Name !! scope="col" | People
|-
| rowspan="2" | Old town || 40000
|-
| style="background:#EAECF0" | New town || 51000
|}"""
        cleaned = clean_wikitext(table)
        for leaked in ["wikitable", "class", "style", "scope", "rowspan", "text-align", "EAECF0"]:
            self.assertNotIn(leaked, cleaned)
        for kept in ["Districts of the city", "Old town", "New town", "People"]:
            self.assertIn(kept, cleaned)

    def test_scriptio_continua(self):
        self.assertTrue(is_scriptio_continua("東京は日本の首都です。東京は日本の首都です。"))
        self.assertFalse(is_scriptio_continua("Dhaka is the capital of Bangladesh."))

    def test_self_closing_ref_does_not_swallow_prose(self):
        article = (
            'প্রথম বাক্য।<ref name="Princeton"/> দ্বিতীয় বাক্য এখানে আছে।<ref name="Princeton" /> '
            "তৃতীয় বাক্য।<ref>{{Cite journal\n|title=Long title\n|journal=Some Journal\n|volume=5\n}}</ref> চতুর্থ বাক্য।\n"
            "== তথ্যসূত্র ==\n<references>\n<ref name=\"Princeton\">Princeton source text</ref>\n</references>\n<references/>\n"
        )
        cleaned = clean_wikitext(article)
        for want in ["প্রথম", "দ্বিতীয়", "তৃতীয়", "চতুর্থ"]:
            self.assertIn(want, cleaned)
        for leak in ["Princeton", "Journal", "title", "volume", "source"]:
            self.assertNotIn(leak, cleaned)
        self.assertEqual(count_words(article), 10)


class TestParseDisplayColumns(unittest.TestCase):
    def test_none_means_default_for_ranking(self):
        self.assertEqual(
            parse_display_columns(None, "total_edits"),
            ["total_edits", "file_uploads", "bytes_added"],
        )
        self.assertEqual(
            parse_display_columns(None, "articles_created"),
            ["total_edits", "file_uploads", "bytes_added", "articles_created"],
        )
        self.assertEqual(
            parse_display_columns(None, "words_created"),
            ["total_edits", "file_uploads", "bytes_added", "words_created"],
        )

    def test_empty_string_means_no_columns(self):
        self.assertEqual(parse_display_columns("", "total_edits"), [])
        self.assertEqual(parse_display_columns("  ", "words_created"), [])

    def test_explicit_list_is_validated_and_ordered(self):
        self.assertEqual(
            parse_display_columns("words_created, total_edits, bogus, words_created", "total_edits"),
            ["total_edits", "words_created"],
        )


class TestFetchWords(unittest.TestCase):
    def setUp(self):
        fake_get.calls = []

    def test_words_ranking_sums_across_wikis(self):
        """Creation-revision words summed across bnwiki + Commons."""
        with patch("worker.poller.requests.get", side_effect=fake_get):
            edits, uploads, bytes_added, articles, words = fetch_user_stats(
                "SomeUser", _event(ranking_metric="words_created")
            )
        self.assertEqual((edits, uploads, bytes_added, articles, words), (5, 1, 330, 3, 11))
        revision_calls = [p for _, p in fake_get.calls if p.get("prop") == "revisions"]
        self.assertEqual(len(revision_calls), 2)  # one per wiki
        self.assertEqual(revision_calls[0]["revids"], "101|102")
        self.assertEqual(revision_calls[1]["revids"], "103")

    def test_words_column_shown_counts_words_even_for_total_edits(self):
        with patch("worker.poller.requests.get", side_effect=fake_get):
            _, _, _, articles, words = fetch_user_stats(
                "SomeUser",
                _event(ranking_metric="total_edits",
                       display_columns="total_edits, words_created"),
            )
        self.assertEqual((articles, words), (3, 11))

    def test_words_not_counted_when_column_hidden(self):
        """Articles ranking without the words column: no revision fetch."""
        with patch("worker.poller.requests.get", side_effect=fake_get):
            _, _, _, articles, words = fetch_user_stats(
                "SomeUser", _event(ranking_metric="articles_created")
            )
        self.assertEqual((articles, words), (3, 0))
        self.assertEqual(
            [p for _, p in fake_get.calls if p.get("prop") == "revisions"], []
        )


class TestWordsRankingValidation(unittest.TestCase):
    def test_words_created_accepted_with_words_column(self):
        metric, namespaces, columns = normalize_ranking_fields(
            EventCreate(
                slug="x", name="X",
                start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                target_wikis="bn.wikipedia.org",
                ranking_metric="words_created", article_namespaces="0",
            )
        )
        self.assertEqual(metric, "words_created")
        self.assertEqual(namespaces, "0")
        self.assertIn("words_created", columns)

    def test_explicit_columns_respected(self):
        _, _, columns = normalize_ranking_fields(
            EventCreate(
                slug="x", name="X",
                start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                target_wikis="bn.wikipedia.org",
                ranking_metric="total_edits",
                display_columns="total_edits, bytes_added",
            )
        )
        self.assertEqual(columns, ["total_edits", "bytes_added"])

    def test_empty_columns_means_hide_all(self):
        _, _, columns = normalize_ranking_fields(
            EventCreate(
                slug="x", name="X",
                start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 2),
                target_wikis="bn.wikipedia.org",
                ranking_metric="total_edits", display_columns="",
            )
        )
        self.assertEqual(columns, [])


class TestWordsOrdering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        models.Base.metadata.create_all(bind=database.engine)
        db = database.SessionLocal()
        user = models.User(username="WordsOrganizer", role="user")
        db.add(user)
        db.commit()
        cls.user_id = user.id
        db.close()

    def test_words_created_ordering_with_tiebreaks(self):
        from fastapi.testclient import TestClient
        from backend.main import app

        db = database.SessionLocal()
        event = models.Event(
            slug="words-event", name="words-event", description="",
            start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 3),
            target_wikis="bn.wikipedia.org",
            ranking_metric="words_created", article_namespaces="0",
            display_columns="total_edits, words_created",
            creator_id=self.user_id,
        )
        db.add(event)
        db.commit()
        for username, edits, articles, words in [
            ("Alice", 20, 5, 400),
            ("Bob", 3, 9, 900),
            ("Carol", 10, 9, 900),
            ("Dave", 1, 2, 900),
        ]:
            db.add(models.EventEditor(
                event_id=event.id, username=username,
                total_edits=edits, file_uploads=0, bytes_added=0,
                articles_created=articles, words_created=words,
            ))
        db.commit()
        db.close()

        with TestClient(app) as client:
            res = client.get("/api/events/words-event/live-stats")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["event"]["ranking_metric"], "words_created")
        self.assertEqual(data["event"]["display_columns"], "total_edits, words_created")
        self.assertEqual(data["global_stats"]["total_words_created"], 3100)
        # 900-word tie: Carol (9 articles) beats Dave (2); Bob (9 articles,
        # 3 edits) loses to Carol on the total-edits tiebreak.
        self.assertEqual(
            [e["username"] for e in data["leaderboard"]],
            ["Carol", "Bob", "Dave", "Alice"],
        )
        self.assertEqual(data["leaderboard"][0]["words_created"], 900)


class TestNoCacheHtml(unittest.TestCase):
    def test_html_pages_are_not_cached(self):
        """After a deploy, a browser must not keep showing the old page
        (e.g. a board without the Words column)."""
        from fastapi.testclient import TestClient
        from backend.main import app

        with TestClient(app) as client:
            for path in ["/", "/dashboard", "/event/wlc26", "/event/wlc26/edit"]:
                res = client.get(path)
                self.assertEqual(res.status_code, 200, path)
                self.assertEqual(
                    res.headers.get("cache-control"), "no-cache", path
                )
            # API JSON responses are unaffected.
            res = client.get("/api/events")
            self.assertNotEqual(res.headers.get("cache-control"), "no-cache")


class TestMigrateV4(unittest.TestCase):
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
                [sys.executable, "migrate_v4.py"], cwd=os.path.dirname(
                    os.path.dirname(os.path.abspath(__file__))),
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

        conn = sqlite3.connect(db_path)
        events_cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        editors_cols = {r[1] for r in conn.execute("PRAGMA table_info(event_editors)")}
        conn.close()
        self.assertIn("display_columns", events_cols)
        self.assertIn("words_created", editors_cols)


class TestLiveFeatherCrossCheck(unittest.TestCase):
    def test_our_count_matches_feather_for_unedited_articles(self):
        """Our port must agree with Feather's reported word_count on the
        same article. Only articles never edited since creation are used,
        so Feather's count (from the creation revision) is unambiguous."""
        import requests

        headers = {"User-Agent": "WikimediaLiveLeaderboard/2.0 test"}
        try:
            articles = requests.get(
                "https://feather.toolforge.org/api/contests/fg3q/articles",
                timeout=20, headers=headers,
            ).json()["items"]
        except Exception as e:  # noqa: BLE001 - network may be unavailable
            self.skipTest(f"Feather API unavailable: {e}")
        checked = 0
        for item in articles:
            if checked >= 3:
                break
            if not item.get("word_count_verified"):
                continue
            wiki = item["wiki_url"]
            title = item["title"]
            try:
                res = requests.get(
                    f"{wiki}/w/api.php",
                    params={
                        "action": "query", "format": "json", "formatversion": "2",
                        "prop": "revisions", "titles": title,
                        "rvprop": "ids|content", "rvslots": "main",
                        "rvdir": "newer", "rvlimit": 1,
                    },
                    headers=headers, timeout=20,
                )
                res.raise_for_status()
                page = res.json()["query"]["pages"][0]
                first = page["revisions"][0]
                # Latest revision too: only use the article if untouched
                # since creation (first rev == latest rev).
                latest = requests.get(
                    f"{wiki}/w/api.php",
                    params={
                        "action": "query", "format": "json", "formatversion": "2",
                        "prop": "revisions", "titles": title,
                        "rvprop": "ids", "rvlimit": 1,
                    },
                    headers=headers, timeout=20,
                ).json()["query"]["pages"][0]["revisions"][0]
                if first["revid"] != latest["revid"]:
                    continue
                content = first["slots"]["main"]["content"]
            except Exception as e:  # noqa: BLE001
                self.skipTest(f"wiki API unavailable: {e}")
            self.assertEqual(
                count_words(content), item["word_count"],
                f"{title} on {wiki}: our count vs Feather's {item['word_count']}",
            )
            checked += 1
        if checked == 0:
            self.skipTest("no unedited verified article found to compare")


if __name__ == "__main__":
    unittest.main()
