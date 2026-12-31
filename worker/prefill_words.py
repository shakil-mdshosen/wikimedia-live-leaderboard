"""Count the words of an event's articles ahead of time, without touching scores.

Counting needs one page request per article. Run this once after the counting
rules change (wordcount.RULES_VERSION), before restarting the poller, so the
leaderboard moves to the new counts in one step instead of editor by editor:

    toolforge jobs run prefill-words --image tool-live/tool-live:latest \
        --command "python3 worker/prefill_words.py <event-slug>"

It can be stopped and started again: counts already saved are kept.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import models  # noqa: E402
from backend.database import SessionLocal  # noqa: E402
from worker import poller  # noqa: E402


def main(slug: str) -> int:
    poller.ensure_word_cache()
    db = SessionLocal()
    event = db.query(models.Event).filter(models.Event.slug == slug).first()
    if not event:
        print(f"No event called {slug}")
        return 1
    rows = [(e.username, e.words_created) for e in event.editors]
    db.expunge_all()
    db.close()

    started, failed = time.time(), []
    print(f"username\told words\tnew words  ({len(rows)} editors)")
    for i, (username, old) in enumerate(rows, 1):
        for attempt in range(8):
            try:
                new = poller.fetch_user_stats(username, event)[4]
                print(f"{username}\t{old}\t{new}\t[{i}/{len(rows)}, {time.time() - started:.0f}s]", flush=True)
                break
            except Exception as e:
                print(f"{username}: try {attempt + 1} failed: {e}", flush=True)
                time.sleep(5 * (attempt + 1))
        else:
            failed.append(username)
    print(f"Done in {time.time() - started:.0f}s, failed: {failed or 'none'}")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 worker/prefill_words.py <event-slug>")
    sys.exit(main(sys.argv[1]))
