import time
import requests
import sys
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

# Bulletproof path resolution so it can import backend regardless of where it's run from
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from backend.database import SessionLocal, engine
from backend import models

try:
    from worker.wordcount import RULES_VERSION, count_rendered_words
except ImportError:  # run as a script from inside worker/
    from wordcount import RULES_VERSION, count_rendered_words

HEADERS = {
    "User-Agent": "WikimediaLiveLeaderboard/2.0 (https://github.com/shakil-mdshosen/wikimedia-live-leaderboard; mds.shakil@example.com)"
}

def parse_article_namespaces(value) -> list[int]:
    """Parse the event's comma-separated namespace list, e.g. "0" or "0, 118".

    Namespace 0 is the main / article namespace. An empty or missing value
    means just the main namespace. Raises ValueError on non-integer or
    negative entries.
    """
    if value is None or str(value).strip() == "":
        return [0]
    namespaces = []
    for part in str(value).split(","):
        part = part.strip()
        if not part:
            continue
        ns = int(part)  # raises ValueError on non-integers
        if ns < 0:
            raise ValueError(f"Namespace IDs must be >= 0, got {ns}")
        if ns not in namespaces:
            namespaces.append(ns)
    if not namespaces:
        return [0]
    return namespaces


# Metric keys that can appear as columns on the public leaderboard, in
# canonical order. The event's display_columns setting picks a subset.
DISPLAY_METRICS = (
    "total_edits",
    "file_uploads",
    "bytes_added",
    "articles_created",
    "words_created",
)
DEFAULT_DISPLAY_COLUMNS = ("total_edits", "file_uploads", "bytes_added")


def parse_display_columns(value, ranking_metric="total_edits") -> list[str]:
    """Parse the event's comma-separated visible-columns setting.

    Unknown keys are dropped and duplicates removed. None (no choice sent,
    or a row created before this setting existed) means the default set —
    plus the ranking metric, so an articles-created / words-created event
    shows the column it ranks by even before anyone touches the setting.
    An explicitly empty string means "show no metric columns".
    """
    if value is None:
        cols = list(DEFAULT_DISPLAY_COLUMNS)
        if ranking_metric in ("articles_created", "words_created"):
            cols.append(ranking_metric)
        return cols
    if str(value).strip() == "":
        return []
    cols = []
    for part in str(value).split(","):
        part = part.strip()
        if part in DISPLAY_METRICS and part not in cols:
            cols.append(part)
    return [m for m in DISPLAY_METRICS if m in cols]


# Seconds to wait for one API answer, so a stuck request cannot stop the job.
REQUEST_TIMEOUT = 60
# Pages asked for in one API request (the limit for normal accounts).
PAGE_BATCH = 50
# Pages rendered at the same time when many articles are new. Kept low: each
# one makes the wiki parse a whole page.
PARSE_WORKERS = 3
# How long after its end an event is still polled. One round over a large event
# takes several minutes, so this must be long enough for a round to start.
FINAL_POLL_GRACE = timedelta(hours=1)
# The wiki no longer shows this revision; it counts 0 words.
GONE_ERRORS = ("nosuchrevid", "missingtitle", "permissiondenied")


def fetch_rendered_word_count(api_url: str, revid: int):
    """Words in one revision, from its rendered HTML (action=parse), the way
    Feather asks for it. None when the revision is gone. Any other failure
    raises: there is no fallback count."""
    response = requests.get(api_url, params={
        "action": "parse",
        "oldid": str(revid),
        "prop": "text",
        "disableeditsection": "1",
        "disabletoc": "1",
        "disablelimitreport": "1",
        "format": "json",
        "formatversion": "2",
    }, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    data = response.json()
    error = data.get("error")
    if error:
        if error.get("code") in GONE_ERRORS:
            return None
        raise RuntimeError(f"parse of revision {revid} failed: {error.get('code')}: {error.get('info')}")
    return count_rendered_words(data["parse"]["text"])


def ensure_word_cache():
    """Create the saved-counts table on databases made before it existed."""
    models.RevisionWords.__table__.create(bind=engine, checkfirst=True)


def _save_word_count(db, wiki: str, revid: int, words: int):
    db.merge(models.RevisionWords(wiki=wiki, revid=revid, rules=RULES_VERSION, words=words))
    try:
        db.commit()
    except IntegrityError:  # another process saved the same revision first
        db.rollback()


def fetch_page_revisions(api_url: str, pageids: list[int], **params) -> dict[int, dict]:
    """The revision asked for of each page (its latest one by default), by page ID."""
    response = requests.get(api_url, params={
        "action": "query",
        "prop": "revisions",
        "pageids": "|".join(str(p) for p in pageids),
        "rvprop": "ids|timestamp",
        "format": "json",
        "formatversion": "2",
        **params,
    }, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    data = response.json()
    if "query" not in data:
        raise RuntimeError(f"reading page versions failed: {data.get('error')}")
    return {p["pageid"]: p["revisions"][0] for p in data["query"]["pages"] if p.get("revisions")}


def fetch_last_revisions(api_url: str, creations: dict[int, int], end_str: str) -> list[int]:
    """The last revision of each article saved up to the event's end.

    Feather counts this version too: an article keeps counting while it is
    being written, and edits made after the end change nothing. creations maps
    page IDs to creation revisions; that one is used when the wiki no longer
    shows another. Pages are followed by ID, so a move does not matter.
    """
    last, edited_later = dict(creations), []
    pageids = list(creations)
    for i in range(0, len(pageids), PAGE_BATCH):
        latest = fetch_page_revisions(api_url, pageids[i : i + PAGE_BATCH])
        for pageid, revision in latest.items():
            if revision["timestamp"] <= end_str:  # same format, so this compares times
                last[pageid] = revision["revid"]
            else:
                edited_later.append(pageid)

    # The API gives an older version for one page at a time only.
    if edited_later:
        with ThreadPoolExecutor(max_workers=PARSE_WORKERS) as pool:
            for found in pool.map(
                lambda p: fetch_page_revisions(api_url, [p], rvstart=end_str, rvdir="older", rvlimit=1),
                edited_later,
            ):
                last.update((pageid, revision["revid"]) for pageid, revision in found.items())
    return list(last.values())


def fetch_words_for_revisions(wiki: str, api_url: str, revids: list[int]) -> int:
    """Count words in the given revisions, using Feather's word counting.

    Counts are saved as they arrive, so an interrupted round continues where
    it stopped.
    """
    revids = list(dict.fromkeys(revids))
    db = SessionLocal()
    try:
        known = {}
        for i in range(0, len(revids), 500):
            rows = db.query(models.RevisionWords).filter(
                models.RevisionWords.wiki == wiki,
                models.RevisionWords.revid.in_(revids[i : i + 500]),
                models.RevisionWords.rules == RULES_VERSION,
            )
            known.update((row.revid, row.words) for row in rows)
        db.commit()  # do not hold a transaction open during the requests

        missing = [r for r in revids if r not in known]
        if missing:
            pool = ThreadPoolExecutor(max_workers=PARSE_WORKERS)
            try:
                futures = {pool.submit(fetch_rendered_word_count, api_url, r): r for r in missing}
                for future in as_completed(futures):
                    words = future.result()
                    if words is not None:
                        known[futures[future]] = words
                        _save_word_count(db, wiki, futures[future], words)
            finally:
                pool.shutdown(cancel_futures=True)
        return sum(known.values())
    finally:
        db.close()


def fetch_user_stats(username: str, event: models.Event) -> tuple[int, int, int, int, int]:
    """
    Fetches the number of edits, file uploads, bytes added, articles created
    and (when the event ranks by words or shows the words column) words in
    the articles the user created, within the event's time boundary and
    target wikis.

    Every metric is summed across ALL target wikis into one total per user,
    so a user contributing on several projects is counted once, combined.
    """
    
    # Event times are stored as Bangladesh Local Time (UTC+6) in the database.
    # We must convert them to UTC for the Wikimedia API (UTC = BD - 6 hours)
    start_utc = event.start_time - timedelta(hours=6)
    end_utc = event.end_time - timedelta(hours=6)
    
    start_str = start_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_str = end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    
    total_edits = 0
    file_uploads = 0
    bytes_added = 0
    articles_created = 0
    words_created = 0

    # Article creation is counted when the event ranks by it, ranks by
    # words in created articles, or shows the words column. Only then do
    # we make the extra API calls, so existing total-edits events keep the
    # same polling cost as before. getattr() keeps this working on
    # databases created before the new columns were migrated in.
    ranking_metric = getattr(event, "ranking_metric", "total_edits") or "total_edits"
    display_columns = parse_display_columns(
        getattr(event, "display_columns", None), ranking_metric
    )
    count_articles = (
        ranking_metric in ("articles_created", "words_created")
        or "words_created" in display_columns
    )
    count_words = (
        ranking_metric == "words_created" or "words_created" in display_columns
    )
    article_namespaces = parse_article_namespaces(
        getattr(event, "article_namespaces", "0")
    ) if count_articles else []
    
    # Target wikis (comma separated)
    wikis = [w.strip() for w in event.target_wikis.split(",") if w.strip()]
    if not wikis:
        wikis = ["commons.wikimedia.org"] # Fallback
        
    for wiki in wikis:
        api_url = f"https://{wiki}/w/api.php"
        
        # 1. Fetch User Contributions (for total edits and bytes added)
        edit_params = {
            "action": "query",
            "format": "json",
            "list": "usercontribs",
            "ucuser": username,
            "ucstart": end_str,    # For ucdir=older, ucstart must be LATER than ucend
            "ucend": start_str,
            "ucdir": "older",
            "uclimit": "max",
            "ucprop": "ids|title|timestamp|flags|sizediff"
        }
        
        # Paginate through contributions
        while True:
            response = requests.get(api_url, params=edit_params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            data = response.json()
            contribs = data.get("query", {}).get("usercontribs", [])
            
            for c in contribs:
                total_edits += 1
                diff = c.get("sizediff", 0)
                if diff > 0:
                    bytes_added += diff
                    
            if "continue" in data:
                edit_params.update(data["continue"])
            else:
                break

        # 1b. Count article creations (only when this event ranks by them,
        # ranks by their words, or shows the words column).
        # ucshow=new keeps only new-page creations and ucnamespace restricts
        # them to the configured namespaces (0 = main / article namespace).
        # Counted per wiki and summed, like total_edits above. The page IDs
        # are kept so the words in each article can be counted below.
        if count_articles:
            article_params = {
                "action": "query",
                "format": "json",
                "list": "usercontribs",
                "ucuser": username,
                "ucstart": end_str,
                "ucend": start_str,
                "ucdir": "older",
                "uclimit": "max",
                "ucprop": "ids|title|timestamp",
                "ucshow": "new",
                "ucnamespace": "|".join(str(ns) for ns in article_namespaces),
            }
            creations = {}  # page ID -> creation revision
            while True:
                response = requests.get(api_url, params=article_params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
                response.raise_for_status()
                data = response.json()
                contribs = data.get("query", {}).get("usercontribs", [])
                articles_created += len(contribs)
                for c in contribs:
                    if c.get("revid") and c.get("pageid"):
                        creations[c["pageid"]] = c["revid"]
                if "continue" in data:
                    article_params.update(data["continue"])
                else:
                    break
            if count_words and creations:
                revids = fetch_last_revisions(api_url, creations, end_str)
                words_created += fetch_words_for_revisions(wiki, api_url, revids)

        # 2. Fetch Log Events (specifically for Uploads)
        # Note: If the event only targets non-Commons, this might return 0 uploads, which is fine.
        log_params = {
            "action": "query",
            "format": "json",
            "list": "logevents",
            "leuser": username,
            "letype": "upload",
            "lestart": end_str,
            "leend": start_str,
            "ledir": "older",
            "lelimit": "max"
        }
        
        while True:
            response = requests.get(api_url, params=log_params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            data = response.json()
            logs = data.get("query", {}).get("logevents", [])
            
            for l in logs:
                # Deduplicate: if an upload also creates a page, it's already counted in usercontribs.
                # Standard practice is to count uploads separately and ignore the overlap in 'total_edits', 
                # or consider it a distinct metric.
                file_uploads += 1
                
            if "continue" in data:
                log_params.update(data["continue"])
            else:
                break

    return total_edits, file_uploads, bytes_added, articles_created, words_created

def poll_all_active_events():
    """Iterates through all active events and updates their editors' stats."""
    db = SessionLocal()
    try:
        now_utc = datetime.utcnow()
        # Active events: start_time is in the past, end_time is in the future (or recently finished)
        events = db.query(models.Event).all()
        
        for event in events:
            # Keep polling for a while after the end, so a round that starts
            # after the end always records the final tallies. fetch_user_stats
            # only counts up to the end time, so extra rounds are harmless.
            end_utc = event.end_time - timedelta(hours=6)
            if now_utc > end_utc + FINAL_POLL_GRACE:
                print(f"Skipping ended event: {event.name} ({event.slug})")
                continue
                
            print(f"Polling event: {event.name} ({event.slug})")
            
            for editor in event.editors:
                try:
                    edits, uploads, b_added, articles, words = fetch_user_stats(editor.username, event)
                    editor.total_edits = edits
                    editor.file_uploads = uploads
                    editor.bytes_added = b_added
                    editor.articles_created = articles
                    editor.words_created = words
                    db.commit()
                except Exception as e:
                    db.rollback()
                    print(f"Error updating stats for {editor.username} in {event.slug}: {e}")
                    
    finally:
        db.close()

if __name__ == "__main__":
    print("Starting Multi-Tenant 5-minute poller...")
    ensure_word_cache()
    while True:
        try:
            print(f"[{datetime.utcnow().isoformat()}] Running polling cycle...")
            poll_all_active_events()
        except Exception as e:
            print(f"Polling cycle failed: {e}")
            
        time.sleep(300)
