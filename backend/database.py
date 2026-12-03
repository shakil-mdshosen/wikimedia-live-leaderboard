from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import os

# Database URL from the environment. Local development defaults to a
# SQLite file; on Toolforge the tool runs on MariaDB (ToolsDB) instead:
#     mysql+pymysql://<user>:<pass>@tools.db.svc.wikimedia.cloud:3306/<user>__live?charset=utf8mb4
# Set it with `toolforge envvars create DATABASE_URL` (it prompts for the
# value; it is never committed to git). See docs/mariadb-migration.md.
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./leaderboard.db")


def create_engine_for_url(url: str):
    """Build the SQLAlchemy engine for a database URL.

    MariaDB gets a small pool with pre-ping (a dead pooled connection is
    dropped instead of failing a request) — ToolsDB is shared, so do not
    hold many idle connections. SQLite keeps its single-thread check off
    and needs no pool settings.
    """
    if url.startswith("mysql"):
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            pool_recycle=3600,
        )
    return create_engine(
        url,
        # check_same_thread is needed only for SQLite
        connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
    )


engine = create_engine_for_url(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

# Columns added after the initial schema. create_all() creates them on fresh
# databases but never adds them to existing ones, so add any missing ones
# here on startup: without this, querying an old database fails with
# "no such column" (500) and the event list comes back empty. Idempotent
# and safe to run on every start; fresh databases skip it (no tables yet)
# and get the columns from create_all() instead.
OPTIONAL_COLUMNS = [
    ("events", "ranking_metric", "VARCHAR DEFAULT 'total_edits'"),
    ("events", "article_namespaces", "VARCHAR DEFAULT '0'"),
    # No DEFAULT on purpose: NULL means "derive from the ranking metric"
    # (see poller.parse_display_columns), which preserves the old
    # behaviour for events created before this setting existed.
    ("events", "display_columns", "VARCHAR"),
    ("event_editors", "articles_created", "INTEGER DEFAULT 0"),
    ("event_editors", "words_created", "INTEGER DEFAULT 0"),
]

def ensure_optional_columns():
    from sqlalchemy import inspect, text
    try:
        with engine.begin() as conn:
            inspector = inspect(conn)
            existing_tables = set(inspector.get_table_names())
            for table, column, ddl in OPTIONAL_COLUMNS:
                if table not in existing_tables:
                    continue
                names = {c["name"] for c in inspector.get_columns(table)}
                if column not in names:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
                    print(f"Added missing column: {table}.{column}")
    except Exception as e:
        # Never block startup on this; the failure will surface on query
        # instead, where it can be diagnosed.
        print(f"Warning: could not check/add optional columns: {e}")

ensure_optional_columns()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
