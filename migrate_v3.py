"""Add optional articles-created ranking to existing databases.

Adds to `events`: ranking_metric, article_namespaces.
Adds to `event_editors`: articles_created.

Note: the app now adds these columns itself on startup
(`backend/database.py: ensure_optional_columns`), so this script is only
needed for a manual migration — e.g. to check the columns before deploying.
It is idempotent: columns that already exist are skipped.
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
    ("events", "ranking_metric", "VARCHAR DEFAULT 'total_edits'"),
    ("events", "article_namespaces", "VARCHAR DEFAULT '0'"),
    ("event_editors", "articles_created", "INTEGER DEFAULT 0"),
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

print("Migration v3 completed successfully!")
