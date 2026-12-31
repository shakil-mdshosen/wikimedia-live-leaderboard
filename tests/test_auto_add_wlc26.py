"""Tests for the temporary WLC26 auto-add script.

Run from the repo root with the project venv:
    .venv/bin/python -m unittest discover -s tests -v

No network: the Feather/live fetches are replaced with fakes.
"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))

from scripts.auto_add_wlc26_editors import (  # noqa: E402
    compute_missing,
    contest_over,
    run,
)


def fake_fetcher_factory(feather_by_code, stats_total, live_names):
    def fetcher(url):
        if url.endswith("/stats"):
            return {"summary": {"total_participants": stats_total}}
        if "live-stats" in url:
            return {"leaderboard": [{"username": name} for name in live_names]}
        code = url.split("/contests/")[1].split("/")[0]
        return {"items": [{"submitter_username": n} for n in feather_by_code.get(code, [])]}

    return fetcher


class TestComputeMissing(unittest.TestCase):
    def test_missing_is_feather_minus_live(self):
        self.assertEqual(
            compute_missing({"a", "b", "c"}, {"a", "c"}),
            ["b"],
        )

    def test_nothing_missing(self):
        self.assertEqual(compute_missing({"a"}, {"a", "b"}), [])


class TestContestOver(unittest.TestCase):
    @staticmethod
    def dhaka(day, hour, minute):
        return datetime(2027, 1, day, hour, minute, tzinfo=timezone(timedelta(hours=6)))

    def test_runs_after_midnight_until_the_end(self):
        self.assertFalse(contest_over(self.dhaka(1, 0, 0)))
        self.assertFalse(contest_over(self.dhaka(1, 5, 59)))

    def test_one_more_run_catches_the_last_joiners(self):
        self.assertFalse(contest_over(self.dhaka(1, 6, 10)))

    def test_stops_after_that(self):
        self.assertTrue(contest_over(self.dhaka(1, 6, 30)))
        self.assertTrue(contest_over(self.dhaka(2, 0, 0)))

    def test_same_moment_in_utc(self):
        self.assertFalse(contest_over(datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)))
        self.assertTrue(contest_over(datetime(2027, 1, 1, 1, 0, tzinfo=timezone.utc)))


class TestRun(unittest.TestCase):
    def test_dry_run_adds_nothing(self):
        added = []
        fetcher = fake_fetcher_factory(
            {"bvyq": ["alice", "bob"], "xyid": ["carol"]},
            stats_total=3,
            live_names=["alice"],
        )
        with patch("scripts.auto_add_wlc26_editors.contest_over", return_value=False):
            code = run(dry_run=True, fetcher=fetcher, adder=added.append)
        self.assertEqual(code, 0)
        self.assertEqual(added, [])

    def test_adds_only_missing(self):
        added = []
        fetcher = fake_fetcher_factory(
            {"bvyq": ["alice", "bob"], "xyid": ["carol"]},
            stats_total=3,
            live_names=["alice"],
        )
        with patch("scripts.auto_add_wlc26_editors.contest_over", return_value=False):
            code = run(dry_run=False, fetcher=fetcher, adder=lambda n: added.append(n) or True)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(added), ["bob", "carol"])

    def test_failed_add_returns_1(self):
        fetcher = fake_fetcher_factory(
            {"bvyq": ["alice", "bob"]},
            stats_total=2,
            live_names=["alice"],
        )
        with patch("scripts.auto_add_wlc26_editors.contest_over", return_value=False):
            code = run(dry_run=False, fetcher=fetcher, adder=lambda n: False)
        self.assertEqual(code, 1)

    def test_stops_after_contest_end(self):
        added = []
        fetcher = fake_fetcher_factory({"bvyq": ["alice"]}, stats_total=1, live_names=[])
        with patch("scripts.auto_add_wlc26_editors.contest_over", return_value=True):
            code = run(dry_run=False, fetcher=fetcher, adder=added.append)
        self.assertEqual(code, 0)
        self.assertEqual(added, [])


if __name__ == "__main__":
    unittest.main()
