"""Tests for the words-created metric and the show/hide column setting.

Run from the repo root with the project venv:
    .venv/bin/python -m unittest discover -s tests -v

The poller tests mock the MediaWiki API (no network). The live test at the
end cross-checks our word count against Feather's own reported word_count
for real Wiki Loves Childhood 2026 articles; it is skipped if the network
or Feather's API is unavailable.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

# Reuse the shared test DB setup / fake API from the articles tests.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_articles_created import PAGE_HISTORY, REV_CONTENT, FakeResponse, _event, fake_get  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from worker import poller  # noqa: E402
from worker.poller import fetch_user_stats, parse_display_columns  # noqa: E402
from worker.wordcount import RULES_VERSION, count_refs, count_rendered_words  # noqa: E402
from backend import database, models  # noqa: E402
from backend.main import EventCreate, normalize_ranking_fields  # noqa: E402

TMPDIR = tempfile.mkdtemp(prefix="leaderboard-words-test-")


class TestWordCountPort(unittest.TestCase):
    """Feather's own test cases (RIFAT712/feather-lite,
    backend/internal/wikitext/htmlcount_test.go) run against the Python port.
    """

    def check(self, cases):
        for name, page, want in cases:
            with self.subTest(name):
                self.assertEqual(count_rendered_words(page), want)

    def test_counted_text(self):
        self.check([
            ("bengali sentence", "<p>ঢাকা বাংলাদেশের রাজধানী।</p>", 3),
            ("references skipped", '<p>ঢাকা<sup class="reference">[১]</sup> শহর</p><div class="reflist"><ol class="references"><li>সূত্র বই</li></ol></div>', 2),
            ("infobox label skipped, value counted", '<table class="infobox"><tbody><tr><th class="infobox-label">পরিচালক</th><td class="infobox-data">জেরেমি পোদেসওয়া</td></tr></tbody></table>', 2),
            ("table cells not glued", "<table><tbody><tr><td>প্রথম</td><td>দ্বিতীয়</td></tr></tbody></table>", 2),
            ("list items, hyphenated name is one word", "<ul><li>কারসিন রোজ - অ্যাম্বার ব্রাউন</li><li>লুনা-মেরি কাটিচ</li></ul>", 6),
            ("ZWJ keeps a word together", "<p>র\u200d্যাব ও পুলিশ</p>", 3),
            ("digits and Latin skipped on a Bengali page", "<p>২০২২ সালে Amber Brown মুক্তি পায় ১৫ জুলাই</p>", 4),
            ("English page", "<p>Dhaka is the capital, founded in 1608.</p>", 6),
            ("figure caption counted", '<figure><img src="x.jpg"><figcaption>নদীর দৃশ্য</figcaption></figure>', 2),
            ("Japanese counts letters", "<p>東京は日本の首都</p>", 8),
            ("Thai tone mark is not a word", "<p>ก่อน</p>", 3),
            ("empty", "", 0),
            ("abbreviation is one word", "<p>এ.সি.পি.এস. সংস্থা</p>", 2),
            ("English contraction is one word", "<p>It doesn’t rain, it isn't cold.</p>", 6),
            ("reference inside infobox value", '<table class="infobox"><tbody><tr><th class="infobox-label">দেশ</th><td>বাংলাদেশ<sup class="reference">[২]</sup></td></tr></tbody></table>', 1),
            ("nested navbox leaves its siblings counted", '<table><tbody><tr><td>প্রথম <div class="navbox">বাদ</div> শেষ</td></tr></tbody></table>', 2),
        ])

    def test_generated_text_is_never_counted(self):
        self.check([(page, page, 0) for page in [
            '<table class="box-Unreferenced plainlinks metadata ambox ambox-content"><tbody><tr><td>এই নিবন্ধটিতে কোনো উৎস নেই</td></tr></tbody></table>',
            '<div class="mbox-small">ছোট বার্তা</div>',
            '<div class="navbox"><table><tbody><tr><td>সম্পর্কিত নিবন্ধ <span class="hatnote">আরও</span></td></tr></tbody></table></div>',
            '<table class="vertical-navbox"><tbody><tr><td>ধারাবাহিক নিবন্ধ</td></tr></tbody></table>',
            '<div class="hatnote">আরও দেখুন</div>',
            '<div id="toc"><ul><li>১ ইতিহাস</li></ul></div>',
            '<div class="toc">সূচিপত্র</div>',
            '<span class="mw-editsection">সম্পাদনা</span>',
            '<div class="catlinks">বিষয়শ্রেণী শহর</div>',
            '<style>.বাংলা{}</style><script>var ক = "লেখা";</script>',
            '<div class="mw-references-wrap"><ol><li>সূত্র</li></ol></div>',
            '<table class="infobox"><tbody><tr><th class="infobox-header">শিরোনাম</th></tr><tr><th>লেবেল</th></tr></tbody></table>',
        ]])

    def test_feather_readme_example(self):
        self.assertEqual(count_rendered_words("""<p><b>অ্যাম্বার ব্রাউন</b> একটি টিভি সিরিজ।<sup class="reference">[১]</sup></p>
<table class="infobox">
  <tr><th class="infobox-label">পরিচালক</th><td>বনি হান্ট</td></tr>
</table>
<ul><li>কারসিন রোজ - অ্যাম্বার ব্রাউন</li></ul>
<p>২০২২ সালে Amber Brown মুক্তি পায়।</p>"""), 14)

    def test_other_contest_languages(self):
        self.check([
            ("Assamese", "<p>অসম ভাৰতৰ এখন ৰাজ্য। Assam 2026</p>", 4),
            ("Nepali", "<p>नेपालको राजधानी काठमाडौँ हो।</p>", 4),
            ("Hausa", "<p>Yara sun ƙware a ɗakin karatu.</p>", 6),
            ("Uzbek", "<p>Oʻzbekiston gʻarbiy viloyati.</p>", 3),
        ])

    def test_refs(self):
        self.assertEqual(count_refs(
            "a<ref>x</ref> <ref name=b/> <!-- <ref>y</ref> --> <nowiki><ref></nowiki>"), 2)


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


def parse_calls():
    return [p["oldid"] for _, p in fake_get.calls if p.get("action") == "parse"]


def history_calls():
    return [p for _, p in fake_get.calls if p.get("prop") == "revisions"]


class TestFetchWords(unittest.TestCase):
    def setUp(self):
        fake_get.calls = []
        poller.ensure_word_cache()
        self.clear_saved_counts()
        self.addCleanup(self.clear_saved_counts)

    def clear_saved_counts(self):
        with database.SessionLocal() as db:
            db.query(models.RevisionWords).delete()
            db.commit()

    def saved(self):
        with database.SessionLocal() as db:
            return {(r.wiki, r.revid): r.words for r in db.query(models.RevisionWords)}

    def fetch(self, get=fake_get, **event):
        with patch("worker.poller.requests.get", side_effect=get):
            return fetch_user_stats("SomeUser", _event(**event))

    def test_words_ranking_sums_across_wikis(self):
        """Words in created articles summed across bnwiki + Commons."""
        self.assertEqual(self.fetch(ranking_metric="words_created"), (5, 1, 330, 3, 11))
        self.assertEqual(sorted(parse_calls()), ["101", "102", "103"])
        self.assertEqual(self.saved(), {
            ("bn.wikipedia.org", 101): 6, ("bn.wikipedia.org", 102): 3,
            ("commons.wikimedia.org", 103): 2,
        })

    def test_each_revision_is_counted_only_once(self):
        first = self.fetch(ranking_metric="words_created")
        fake_get.calls = []
        self.assertEqual(self.fetch(ranking_metric="words_created"), first)
        self.assertEqual(parse_calls(), [])

    def test_counts_saved_with_old_rules_are_redone(self):
        with database.SessionLocal() as db:
            db.add(models.RevisionWords(wiki="bn.wikipedia.org", revid=101, rules=RULES_VERSION - 1, words=999))
            db.commit()
        self.assertEqual(self.fetch(ranking_metric="words_created")[4], 11)
        self.assertEqual(self.saved()[("bn.wikipedia.org", 101)], 6)

    def test_failed_page_raises_and_is_not_saved(self):
        def failing(url, params=None, **kwargs):
            if params.get("oldid") == "102":
                return FakeResponse({"error": {"code": "ratelimited", "info": "slow down"}})
            return fake_get(url, params, **kwargs)

        with self.assertRaisesRegex(RuntimeError, "ratelimited"):
            self.fetch(failing, ranking_metric="words_created")
        self.assertNotIn(("bn.wikipedia.org", 102), self.saved())

    def test_deleted_revision_counts_nothing(self):
        def gone(url, params=None, **kwargs):
            if params.get("oldid") == "102":
                return FakeResponse({"error": {"code": "nosuchrevid", "info": "gone"}})
            return fake_get(url, params, **kwargs)

        self.assertEqual(self.fetch(gone, ranking_metric="words_created")[4], 8)
        self.assertNotIn(("bn.wikipedia.org", 102), self.saved())

    def test_text_added_during_the_event_counts(self):
        """Saved as a stub, written later: the last version is counted, and a
        new version is counted again in the next round."""
        with patch.dict(REV_CONTENT, {111: "<p>ঢাকা বাংলাদেশের রাজধানী ও বৃহত্তম শহর এখন</p>", 121: "<p>ঢাকা শহর</p>"}):
            with patch.dict(PAGE_HISTORY, {1: PAGE_HISTORY[1] + [(111, "2026-12-02T17:59:59Z")]}):
                self.assertEqual(self.fetch(ranking_metric="words_created"), (5, 1, 330, 3, 12))
                self.assertEqual(sorted(parse_calls()), ["102", "103", "111"])
            with patch.dict(PAGE_HISTORY, {1: PAGE_HISTORY[1] + [(121, "2026-12-02T18:00:00Z")]}):
                self.assertEqual(self.fetch(ranking_metric="words_created")[4], 7)

    def test_edits_after_the_end_do_not_count(self):
        with patch.dict(REV_CONTENT, {111: "<p>ঢাকা শহর</p>"}), patch.dict(PAGE_HISTORY, {
            1: PAGE_HISTORY[1] + [(111, "2026-12-02T12:00:00Z"), (112, "2026-12-02T18:00:01Z"), (113, "2026-12-09T00:00:00Z")],
            2: PAGE_HISTORY[2] + [(122, "2026-12-05T00:00:00Z")],
        }):
            self.assertEqual(self.fetch(ranking_metric="words_created")[4], 7)
        self.assertEqual(sorted(parse_calls()), ["102", "103", "111"])
        # One request per wiki, and one for each page edited after the end.
        self.assertEqual(sorted(p["pageids"] for p in history_calls()), ["1", "1|2", "2", "3"])

    def test_page_missing_from_the_history_uses_its_creation(self):
        with patch.dict(PAGE_HISTORY):
            del PAGE_HISTORY[2]
            self.assertEqual(self.fetch(ranking_metric="words_created")[4], 11)

    def test_history_is_read_in_batches(self):
        creations = {pageid: 1000 + pageid for pageid in range(1, 121)}
        history = {pageid: [(2000 + pageid, "2026-12-01T00:00:00Z")] for pageid in creations}
        with patch.dict(PAGE_HISTORY, history), patch("worker.poller.requests.get", side_effect=fake_get):
            revids = poller.fetch_last_revisions("https://bn.wikipedia.org/w/api.php", creations, "2026-12-02T18:00:00Z")
        self.assertEqual(revids, [2000 + pageid for pageid in creations])
        self.assertEqual([len(p["pageids"].split("|")) for p in history_calls()], [50, 50, 20])

    def test_failed_history_raises(self):
        """A failed answer must not look like 'nothing was added'."""
        def failing(url, params=None, **kwargs):
            if params.get("prop") == "revisions":
                return FakeResponse({"error": {"code": "ratelimited", "info": "slow down"}})
            return fake_get(url, params, **kwargs)

        with self.assertRaisesRegex(RuntimeError, "ratelimited"):
            self.fetch(failing, ranking_metric="words_created")

    def test_words_column_shown_counts_words_even_for_total_edits(self):
        _, _, _, articles, words = self.fetch(
            ranking_metric="total_edits", display_columns="total_edits, words_created")
        self.assertEqual((articles, words), (3, 11))

    def test_words_not_counted_when_column_hidden(self):
        """Articles ranking without the words column: no page is fetched."""
        _, _, _, articles, words = self.fetch(ranking_metric="articles_created")
        self.assertEqual((articles, words), (3, 0))
        self.assertEqual(parse_calls(), [])


class TestFinalPoll(unittest.TestCase):
    """A round takes minutes, so an event must still be polled after its end."""

    @classmethod
    def setUpClass(cls):
        models.Base.metadata.create_all(bind=database.engine)
        now = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=6)  # stored as UTC+6
        db = database.SessionLocal()
        for slug, ended_ago in [("just-ended", timedelta(minutes=30)), ("long-ended", timedelta(hours=3))]:
            event = models.Event(slug=slug, name=slug, start_time=now - timedelta(days=2),
                                 end_time=now - ended_ago, target_wikis="bn.wikipedia.org")
            event.editors.append(models.EventEditor(username=f"{slug}-editor"))
            db.add(event)
        db.commit()
        db.close()

    def test_polls_after_the_end_then_stops(self):
        with patch("worker.poller.fetch_user_stats", return_value=(7, 0, 0, 0, 0)) as fetch, patch("builtins.print"):
            poller.poll_all_active_events()
        polled = [call.args[0] for call in fetch.call_args_list]
        self.assertIn("just-ended-editor", polled)
        self.assertNotIn("long-ended-editor", polled)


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
    def test_our_count_matches_feather(self):
        """Our count must agree with the word_count Feather reports: the last
        version saved before the contest's end."""
        import requests

        headers = {"User-Agent": "WikimediaLiveLeaderboard/2.0 test"}
        try:
            contest = "https://feather.toolforge.org/api/contests/bvyq"
            end = requests.get(contest, timeout=20, headers=headers).json()["end_date"]
            articles = requests.get(
                f"{contest}/articles?limit=20", timeout=20, headers=headers,
            ).json()["items"]
        except Exception as e:  # noqa: BLE001 - network may be unavailable
            self.skipTest(f"Feather API unavailable: {e}")
        api = "https://bn.wikipedia.org/w/api.php"
        checked = 0
        for item in articles[:3]:
            try:
                page = requests.get(api, params={
                    "action": "query", "format": "json", "formatversion": "2",
                    "prop": "revisions", "titles": item["title"], "rvprop": "ids", "rvlimit": 1,
                }, headers=headers, timeout=20).json()["query"]["pages"][0]
                creation = {page["pageid"]: page["revisions"][0]["revid"]}
                ours = poller.fetch_rendered_word_count(api, poller.fetch_last_revisions(api, creation, end)[0])
            except Exception as e:  # noqa: BLE001
                self.skipTest(f"wiki API unavailable: {e}")
            self.assertEqual(ours, item["word_count"], item["title"])
            checked += 1
        if not checked:
            self.skipTest("Feather returned no articles to compare")


if __name__ == "__main__":
    unittest.main()
