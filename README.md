# Wikimedia Live Leaderboard

A real-time, multi-tenant leaderboard application designed to track contributions during Wikimedia edit-a-thons and events. 

This tool is built to run on **Wikimedia Cloud Services (Toolforge)**. It allows administrators to create tracking events, set time boundaries, add editors, and display a live updating leaderboard tracking **Total Edits**, **File Uploads**, and **Bytes Added** across target wikis.

---

## 🌟 Features

* **Multi-Tenant Architecture**: Host multiple distinct events (e.g., `/event/dhaka-editathon`, `/event/wiki-loves-earth`) simultaneously from a single deployment.
* **Wikimedia OAuth 2.0 Integration**: Secure login using Wikimedia accounts. Only the event creator or the superadmin can manage an event.
* **Live Stats Polling**: A continuous backend worker queries Wikimedia APIs every 5 minutes. The frontend pulls these stats every 30 seconds to provide a "live" feel.
* **Optional Articles-Created Ranking**: When creating or editing an event, the organizer can choose to rank the leaderboard by **Articles Created** instead of total edits. Only new pages created in the chosen namespaces during the event period are counted — namespace **0** (the main / article namespace) by default, e.g. `0, 118` also counts Drafts. This is opt-in; events without it behave exactly as before. A user's contributions are summed across all of the event's target wikis into one combined total, so the same user on several projects appears once.
* **Optional Words-Created Ranking**: The organizer can also rank by **Words Created** — the words in the articles each editor created. Word counting follows Feather's rules (RIFAT712/feather-lite, `backend/internal/wikitext/htmlcount.go`, ported to Python in `worker/wordcount.py`): words are counted in the page as readers see it. Paragraphs, headings, lists, tables, infobox values and captions count; references, banners, navigation boxes, infobox labels, numbers, and Latin-only words on a page in another script do not. Like Feather, the board counts the last version of each article saved before the event ends: text added after the first save counts, also when someone else added it, and edits after the end change nothing. Unlike Feather, it counts every article an editor created, not only submitted ones. Counting a version needs one page request, so each count is saved in the `revision_words` table and never fetched again.
* **Leaderboard Columns (show / hide)**: When creating or editing an event, the organizer ticks which metric columns appear on the public board — Total Edits, File Uploads, Bytes Added, Articles Created, Words Created. The column the board ranks by is ticked automatically. Untick a column to hide it from the public leaderboard (stat cards follow the same setting). Old events keep their previous look: the base three columns, plus the ranking column for articles-/words-created events.
* **Graceful Conclusion**: When an event's end time is reached, the UI automatically transitions to an "Event has ended" state, and the background poller stops querying the API for that event, safely preserving the final tallies in the database.
* **Scoreboard UI**: One design shared by every page, in the community logo's blue, green and red. The public leaderboard has a live countdown, the event's combined totals, a top three, and a bar for every editor's score. Rows slide and show arrows when ranks change, and a full-screen **Present** mode is there for projecting the board at an event. The home page shows each live event with its current top three. On phones the extra columns move under the editor's name, so nothing scrolls sideways.
* **Light & Dark Themes**: Every page follows the device's light or dark setting by default. Visitors can pick System, Light or Dark from the theme menu in the top bar; the choice is remembered in the browser.

---

## 🏗️ Architecture Stack

* **Backend**: Python 3.11 + FastAPI + Uvicorn
* **Database**: SQLite + SQLAlchemy (ORM) for local development; MariaDB on Toolforge ToolsDB for production — set `DATABASE_URL` to a `mysql+pymysql://...?charset=utf8mb4` URL (see `docs/mariadb-migration.md` for the full SQLite → MariaDB migration guide and the loader script).
* **Frontend**: Vanilla HTML / CSS / JavaScript (No build step required for frontend assets)
* **Background Worker**: Custom Python continuous loop script (`worker/poller.py`)
* **Deployment**: Toolforge Buildservice (Cloud Native Buildpacks)
* **Fonts**: Anek Bangla (Latin + Bangla), loaded from Toolforge's own font mirror (`tools-static.wmflabs.org/fontcdn`), so visitors' browsers never contact Google.

### Directory Structure

```text
wikimedia-live-leaderboard/
├── backend/
│   ├── main.py        # FastAPI application, route handlers, and REST API
│   ├── auth.py        # OAuth 2.0 authentication flow with Wikimedia
│   ├── database.py    # SQLAlchemy setup and session management
│   └── models.py      # Database schema (User, Event, EventEditor)
├── frontend/          # Static HTML/CSS/JS files
│   ├── home.html      # Landing page displaying all active events
│   ├── dashboard.html # User hub for managing their own events
│   ├── event.html     # The public, read-only live leaderboard
│   ├── edit.html      # Admin-only page for editing event settings/editors
│   ├── app.css        # Shared stylesheet for all pages
│   ├── favicon.svg    # Browser tab icon
│   └── app.js         # Shared helpers for all pages (icons, toasts, time, tags)
├── worker/
│   └── poller.py      # Continuous script that queries Wikimedia APIs
├── .env.template      # Template for environment variables
├── requirements.txt   # Python dependencies
└── jobs.yaml          # Toolforge continuous jobs configuration
```

---

## 🚀 Deployment Guide (Wikimedia Toolforge)

These instructions assume you are deploying to a Toolforge tool account (e.g., `tools.live`).

### 1. Initial Setup

SSH into the Toolforge bastion and switch to your tool account:
```bash
become <your-tool-name>
mkdir -p ~/src
cd ~/src
git clone https://github.com/shakil-mdshosen/wikimedia-live-leaderboard.git .
```

### 2. Configure Environment Variables

Create a `.env` file in the root of the project (`~/src/.env`) and define your OAuth credentials:
```ini
WIKIMEDIA_CLIENT_ID="your_oauth_client_id_here"
WIKIMEDIA_CLIENT_SECRET="your_oauth_client_secret_here"
OAUTH_CALLBACK_URL="https://<your-tool-name>.toolforge.org/oauth/callback"
```
*(You can generate OAuth 2.0 credentials on Meta-Wiki at Special:OAuthConsumerRegistration).*

### 3. Deploy the Webservice

This project uses the Toolforge Buildservice. To build the container image and start the web server:

```bash
# 1. Start the build process
toolforge build start https://github.com/shakil-mdshosen/wikimedia-live-leaderboard.git

# 2. Wait for the build to finish successfully
toolforge build show

# 3. Start the webservice mapping to the built image
toolforge webservice buildservice restart --mount all
```
*Note: `--mount all` is critical as it mounts the NFS file system so the SQLite database is persisted across container restarts.*

### 4. Start the Background Poller

The background poller (`worker/poller.py`) is responsible for fetching stats from the Wikimedia API. It runs as a continuous Toolforge job.

```bash
# Load the jobs configuration
toolforge jobs load jobs.yaml
```

It runs inside the tool's built image, so build the image (step 3) first. You can check that it is running, and its logs, at any time:
```bash
toolforge jobs list
toolforge jobs logs stream-listener
```

---

## 🛠️ Modifying the Application

### Changing the Frontend (HTML/CSS/JS)
Frontend files are baked into the container image during the build process. If you modify any file inside `frontend/`, you **must** rebuild the image:
```bash
cd ~/src
git pull
toolforge build start https://github.com/shakil-mdshosen/wikimedia-live-leaderboard.git
# Wait for SUCCESS...
toolforge webservice buildservice restart --mount all
```

### Changing the Background Poller (`worker/`)
The poller runs from the same built image as the website. After changing anything in `worker/` or `backend/`, rebuild and restart both:
```bash
toolforge build start https://github.com/shakil-mdshosen/wikimedia-live-leaderboard.git
# Wait for SUCCESS...
toolforge webservice buildservice restart --mount all
toolforge jobs restart stream-listener
```
If the word-counting rules changed (for example `RULES_VERSION` in `worker/wordcount.py`), count the running event's articles before restarting, so its scores change in one step:
```bash
toolforge jobs run prefill-words --image tool-live/tool-live:latest --command "python3 worker/prefill_words.py <event-slug>"
```

---

## 🛡️ Guidelines & Security

1. **Superadmin Privileges**: By default, the system recognizes the user `MdsShakil` as the superadmin in `backend/auth.py`. The superadmin can edit and delete *any* event. To change the superadmin, update the username logic in `backend/auth.py`.
2. **Database Migrations**: Because this uses SQLite (`app.db`), schema changes require a migration script (like `migrate_v2.py` / `migrate_v3.py` / `migrate_v4.py`) or manually deleting the `app.db` file to recreate the tables from scratch. After pulling a change that adds columns, run the matching migration, e.g. `python migrate_v4.py` for the words-created / display-columns columns. The app also adds missing columns automatically on startup (`backend/database.py`), so a missed migration step no longer breaks the event list.
3. **API Limits**: The background poller is designed to fetch in 5-minute increments using `uclimit=max` to respect Wikimedia API rate limits. Be cautious about lowering the 5-minute sleep interval, as polling too frequently for events with hundreds of users could trigger API blocks. Articles-created events make one extra `usercontribs` call (with `ucshow=new`) per wiki per editor per cycle; events that rank by words or show the words column additionally fetch the creation revision of each new article (batched, 50 per call) to count its words; total-edits events make no extra call.

---

**Created by**: [Shakil Hosen](https://meta.wikimedia.org/wiki/User:MdsShakil)
