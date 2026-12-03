"""Add words-created ranking and per-event leaderboard columns.

Adds to `events`:
  - display_columns VARCHAR (nullable)
      Comma-separated leaderboard columns shown on the public event page.
      NULL means the default for the event's ranking metric (the base
      three, plus the ranking metric when it is articles_created or
      words_created). Empty string means "show no metric columns".

Adds to `event_editors`:
  - words_created INTEGER DEFAULT 0

Run from the project root on Toolforge / locally after pulling:
    python migrate_v4.py

Idempotent: columns that already exist are skipped. Fresh databases do not
need this — `models.Base.metadata.create_all` creates the columns, and the
app also adds missing columns on startup (backend/database.py).
"""
import sqlite3
import os

DB_PATH = os.environ.get("LEADERBOARD_DB", "leaderboard.db")

if not os.path.exists(DB_PATH):
    print("Database not found. Nothing to migrate (fresh DBs get the columns from models.py).")
    exit(0)

conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()

columns_to_add = [
    ("events", "display_columns", "VARCHAR"),
    ("event_editors", "words_created", "INTEGER DEFAULT 0"),
]

for table, col_name, col_type in columns_to_add:
    try:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")
        print(f"Successfully added column: {table}.{col_name}")
    except sqlite3.OperationalError as e:
        if "duplicate column name" in str(e).lower():
            print(f"Column {table}.{col_name} already exists. Skipping.")
        else:
            print(f"Error adding {table}.{col_name}: {e}")

conn.commit()
conn.close()

print("Migration v4 completed successfully!")
