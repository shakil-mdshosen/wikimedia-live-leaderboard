import time
import requests
import sys
import os
from datetime import datetime, timezone

# Bulletproof path resolution so it can import backend regardless of where it's run from
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.orm import Session
from backend.database import SessionLocal
from backend import models

try:
    from worker.wordcount import count_words
except ImportError:  # run as a script from inside worker/
    from wordcount import count_words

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


def fetch_words_for_revisions(api_url: str, revids: list[int]) -> int:
    """Count words in the given revisions, using Feather's word counting.

    The revids are the creation revisions of articles the user created, so
    this counts the words of each article as the user created it — the same
    thing Feather reports for a submission (its FetchPageInfo counts the
    first revision). Fetched in batches of 50 (the API's revids limit).
    """
    total = 0
    for i in range(0, len(revids), 50):
        batch = revids[i : i + 50]
        params = {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "prop": "revisions",
            "revids": "|".join(str(r) for r in batch),
            "rvprop": "content",
            "rvslots": "main",
        }
        response = requests.get(api_url, params=params, headers=HEADERS)
        response.raise_for_status()
        data = response.json()
        for page in data.get("query", {}).get("pages", []):
            for rev in page.get("revisions", []) or []:
                content = rev.get("slots", {}).get("main", {}).get("content") or ""
                total += count_words(content)
    return total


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
    from datetime import timedelta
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
            response = requests.get(api_url, params=edit_params, headers=HEADERS)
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
        # Counted per wiki and summed, like total_edits above. The creation
        # revision IDs are kept so the words in each article as created can
        # be counted below, exactly as Feather counts a submission.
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
            creation_revids = []
            while True:
                response = requests.get(api_url, params=article_params, headers=HEADERS)
                response.raise_for_status()
                data = response.json()
                contribs = data.get("query", {}).get("usercontribs", [])
                articles_created += len(contribs)
                for c in contribs:
                    if c.get("revid"):
                        creation_revids.append(c["revid"])
                if "continue" in data:
                    article_params.update(data["continue"])
                else:
                    break
            if count_words and creation_revids:
                words_created += fetch_words_for_revisions(api_url, creation_revids)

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
            response = requests.get(api_url, params=log_params, headers=HEADERS)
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
            # Skip if the event has been over for more than 6 minutes
            # We allow a 6-minute grace period to do one final poll after the event ends
            from datetime import timedelta
            end_utc = event.end_time - timedelta(hours=6)
            if now_utc > end_utc + timedelta(minutes=6):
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
    while True:
        try:
            print(f"[{datetime.utcnow().isoformat()}] Running polling cycle...")
            poll_all_active_events()
        except Exception as e:
            print(f"Polling cycle failed: {e}")
            
        time.sleep(300)
