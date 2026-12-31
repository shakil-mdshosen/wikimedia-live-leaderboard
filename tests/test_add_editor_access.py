"""Tests for who may add editors to an event.

Only the event's creator or a superadmin may, the same rule as removing an
editor. The session cookies here are real signed ones, so the actual login
check runs. fetch_user_stats is mocked: no test contacts a wiki.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

# Point the app at a throwaway DB *before* importing backend.main, which
# creates tables on import via database.py / models.py.
TMPDIR = tempfile.mkdtemp(prefix="leaderboard-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(TMPDIR, 'test.db')}"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import auth, database, models  # noqa: E402
from backend.main import app  # noqa: E402

SLUG = "access-event"
URL = f"/api/events/{SLUG}/editors"


def session_for(username, secret=None, expires_in=timedelta(hours=1)):
    return jwt.encode(
        {"sub": username, "exp": datetime.now(timezone.utc) + expires_in},
        secret or auth.JWT_SECRET,
        algorithm=auth.ALGORITHM,
    )


class TestAddEditorAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        models.Base.metadata.create_all(bind=database.engine)
        db = database.SessionLocal()
        creator = models.User(username="AccessCreator", role="user")
        db.add_all([
            creator,
            models.User(username="AccessOther", role="user"),
            models.User(username="AccessAdmin", role="superadmin"),
        ])
        db.commit()
        db.add(models.Event(
            slug=SLUG, name=SLUG, description="",
            start_time=datetime(2026, 12, 1), end_time=datetime(2026, 12, 3),
            target_wikis="bn.wikipedia.org", creator_id=creator.id,
        ))
        db.commit()
        db.close()

    def setUp(self):
        patcher = patch("backend.main.poller.fetch_user_stats", return_value=(7, 1, 300, 0, 0))
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)

    def add(self, editor, session=None, url=URL):
        with TestClient(app) as client:
            if session:
                client.cookies.set("session", session)
            return client.post(url, json={"username": editor})

    def on_board(self, editor):
        db = database.SessionLocal()
        try:
            return db.query(models.EventEditor).filter_by(username=editor).first()
        finally:
            db.close()

    def assert_refused(self, response, status, editor):
        self.assertEqual(response.status_code, status)
        self.assertIsNone(self.on_board(editor))
        self.fetch.assert_not_called()

    def test_logged_out_is_refused(self):
        self.assert_refused(self.add("AnonAdded"), 401, "AnonAdded")

    def test_forged_session_is_refused(self):
        forged = session_for("AccessCreator", secret="not-the-server-secret-but-long-enough")
        self.assert_refused(self.add("ForgedAdded", forged), 401, "ForgedAdded")

    def test_expired_session_is_refused(self):
        expired = session_for("AccessCreator", expires_in=timedelta(hours=-1))
        self.assert_refused(self.add("ExpiredAdded", expired), 401, "ExpiredAdded")

    def test_user_who_does_not_own_the_event_is_refused(self):
        self.assert_refused(self.add("OtherAdded", session_for("AccessOther")), 403, "OtherAdded")

    def test_creator_can_add_and_stats_are_saved(self):
        response = self.add("CreatorAdded", session_for("AccessCreator"))
        self.assertEqual(response.status_code, 200)
        editor = self.on_board("CreatorAdded")
        self.assertEqual((editor.total_edits, editor.file_uploads, editor.bytes_added), (7, 1, 300))

    def test_superadmin_can_add_to_any_event(self):
        response = self.add("AdminAdded", session_for("AccessAdmin"))
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(self.on_board("AdminAdded"))

    def test_unknown_event_is_404_only_after_login(self):
        url = "/api/events/no-such-event/editors"
        self.assertEqual(self.add("Nobody", url=url).status_code, 401)
        self.assertEqual(self.add("Nobody", session_for("AccessCreator"), url).status_code, 404)


if __name__ == "__main__":
    unittest.main()
