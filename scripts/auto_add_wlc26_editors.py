"""Temporary auto-add for Wiki Loves Childhood 2026 (event wlc26).

Every run, compare the Feather contest fg3q participants (all six
sub-contests) against the live leaderboard event wlc26 and add anyone
missing, so new contributors appear on the board without manual work.

TEMPORARY: for this event only. The contest ends on 1 Jan 2027 at 05:59
Bangladesh time (31 Dec 2026, 23:59 UTC). The script does nothing after
LAST_RUN, and the Toolforge cron job running it (jobs.yaml,
wlc26-auto-add-editors) must then be removed along with the 2-hourly
monitoring cron.

Runs on Toolforge as a cron job every 10 minutes:
    python3 scripts/auto_add_wlc26_editors.py

Stdlib only, so it also runs with plain python3 anywhere. Usage:
    python3 scripts/auto_add_wlc26_editors.py [--dry-run]

Exit code 0 when every missing editor was added (or none was missing),
1 when any add failed.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# --- Scoped to this event only -------------------------------------------
FEATHER_CONTEST = "fg3q"  # Wiki Loves Childhood 2026 (umbrella contest)
FEATHER_SUB_CONTESTS = {
    "307p": "ha.wikipedia.org",
    "v3v7": "uz.wikipedia.org",
    "z8wf": "ne.wikipedia.org",
    "ars6": "dty.wikipedia.org",
    "bvyq": "bn.wikipedia.org",
    "xyid": "as.wikipedia.org",
}
LIVE_EVENT_SLUG = "wlc26"
DHAKA = ZoneInfo("Asia/Dhaka")
CONTEST_END = datetime(2027, 1, 1, 5, 59, tzinfo=DHAKA)  # same as the live event
# The job runs every 10 minutes: a little longer catches whoever joined last.
# Their score still only counts work done before the end.
LAST_RUN = CONTEST_END + timedelta(minutes=30)

FEATHER_API = "https://feather.toolforge.org/api/contests"
LIVE_BASE = os.environ.get("LIVE_BASE_URL", "https://live.toolforge.org").rstrip("/")

USER_AGENT = "live-leaderboard-auto-add/1.0"
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3


def log(message):
    print(f"[{datetime.now(DHAKA).strftime('%Y-%m-%d %H:%M:%S %Z')}] {message}", flush=True)


def fetch_json(url):
    """GET a JSON URL, retrying up to MAX_RETRIES times."""
    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                return json.load(response)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            log(f"fetch failed (attempt {attempt}/{MAX_RETRIES}): {url}: {exc}")
            time.sleep(2 * attempt)
    raise RuntimeError(f"could not fetch {url} after {MAX_RETRIES} attempts: {last_error}")


def fetch_feather_usernames(fetcher=fetch_json):
    """All unique submitter usernames across the six fg3q sub-contests."""
    usernames = set()
    for code in FEATHER_SUB_CONTESTS:
        data = fetcher(f"{FEATHER_API}/{code}/articles?limit=500")
        for item in data.get("items") or []:
            name = item.get("submitter_username")
            if name:
                usernames.add(name)
    return usernames


def fetch_feather_participant_count(fetcher=fetch_json):
    """Cross-check count from the umbrella contest stats endpoint."""
    data = fetcher(f"{FEATHER_API}/{FEATHER_CONTEST}/stats")
    return data["summary"]["total_participants"]


def fetch_live_usernames(fetcher=fetch_json):
    """Usernames currently on the live leaderboard event wlc26."""
    data = fetcher(f"{LIVE_BASE}/api/events/{LIVE_EVENT_SLUG}/live-stats")
    return {row["username"] for row in data.get("leaderboard", [])}


def compute_missing(feather_usernames, live_usernames):
    """Usernames on Feather but not on the live board, sorted."""
    return sorted(feather_usernames - live_usernames)


def add_editor(username):
    """Add one editor to the live event. Returns True on success.

    A 400 "already registered" response is treated as success: the editor
    appeared on the board between our check and this call.
    """
    url = f"{LIVE_BASE}/api/events/{LIVE_EVENT_SLUG}/editors"
    body = json.dumps({"username": username}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            log(f"added {username} (HTTP {response.status})")
            return True
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        if exc.code == 400 and "already registered" in detail:
            log(f"already on board: {username}")
            return True
        log(f"FAILED to add {username}: HTTP {exc.code}: {detail}")
        return False
    except (urllib.error.URLError, TimeoutError) as exc:
        log(f"FAILED to add {username}: {exc}")
        return False


def contest_over(now=None):
    """True once the contest has ended and the last joiners were added."""
    return (now or datetime.now(DHAKA)) > LAST_RUN


def run(dry_run=False, fetcher=fetch_json, adder=add_editor):
    if contest_over():
        log(f"contest ended {CONTEST_END:%Y-%m-%d %H:%M}; nothing to do (remove this job).")
        return 0

    feather = fetch_feather_usernames(fetcher)
    try:
        expected = fetch_feather_participant_count(fetcher)
        if expected != len(feather):
            log(f"WARNING: stats say {expected} participants but collected {len(feather)} unique names")
    except Exception as exc:  # cross-check only; the collected set still stands
        log(f"WARNING: could not cross-check participant count: {exc}")

    live = fetch_live_usernames(fetcher)
    missing = compute_missing(feather, live)
    log(f"Feather: {len(feather)} participants, live: {len(live)} editors, missing: {len(missing)}")

    if not missing:
        return 0
    if dry_run:
        for name in missing:
            log(f"would add: {name}")
        return 0

    failures = 0
    for name in missing:
        if not adder(name):
            failures += 1
    if failures:
        log(f"{failures} of {len(missing)} adds failed")
        return 1
    log(f"added {len(missing)} editor(s) to {LIVE_EVENT_SLUG}")
    return 0


def main(argv=None):
    dry_run = "--dry-run" in (argv or sys.argv[1:])
    try:
        return run(dry_run=dry_run)
    except Exception as exc:
        log(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
