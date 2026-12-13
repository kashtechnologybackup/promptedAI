"""One-time copy of the local SQLite app data into configured PostgreSQL."""

import re
import sqlite3
from pathlib import Path

from . import create_app
from .db import get_db


IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")


def _ordered_tables(source, candidates):
    candidate_set = set(candidates)
    dependencies = {name: set() for name in candidates}
    for name in candidates:
        for foreign_key in source.execute(f'PRAGMA foreign_key_list("{name}")'):
            parent = foreign_key[2]
            if parent in candidate_set and parent != name:
                dependencies[name].add(parent)
    ordered = []
    remaining = set(candidates)
    while remaining:
        ready = sorted(name for name in remaining if not (dependencies[name] & remaining))
        if not ready:
            ready = sorted(remaining)
        ordered.extend(ready)
        remaining.difference_update(ready)
    return ordered


def migrate():
    app = create_app()
    if not app.config.get("DATABASE_URL"):
        raise SystemExit("Set DATABASE_URL to the destination PostgreSQL database first.")
    sqlite_path = Path(app.instance_path) / app.config["DATABASE"]
    if not sqlite_path.is_file():
        raise SystemExit(f"Local SQLite database not found: {sqlite_path}")

    with sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True) as source:
        source.row_factory = sqlite3.Row
        source.execute("BEGIN")
        source_tables = {
            row[0] for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        with app.app_context():
            target = get_db()
            existing_users = target.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if existing_users:
                raise SystemExit("Destination PostgreSQL already has users; migration stopped to prevent merging accounts.")
            target_tables = {
                row[0] for row in target.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
                )
            }
            retired_tables = {"admin_login_attempts", "help_conversations", "help_messages"}
            missing = source_tables - target_tables - retired_tables
            if missing:
                raise SystemExit(f"Missing destination tables: {sorted(missing)}")
            tables = _ordered_tables(source, sorted(source_tables & target_tables))
            copied_total = 0
            for table in tables:
                if not IDENTIFIER.fullmatch(table):
                    raise SystemExit(f"Unexpected table name; migration stopped: {table!r}")
                source_columns = [row[1] for row in source.execute(f'PRAGMA table_info("{table}")')]
                target_columns = {
                    row[0] for row in target.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = ?",
                        (table,),
                    )
                }
                columns = [column for column in source_columns if column in target_columns]
                if len(columns) != len(source_columns):
                    raise SystemExit(f"Destination is missing columns in {table}.")
                if target.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                    raise SystemExit(f"Destination table {table} is not empty.")
                if any(not IDENTIFIER.fullmatch(column) for column in columns):
                    raise SystemExit(f"Unexpected column name in {table}; migration stopped.")
                quoted_columns = ", ".join(f'"{column}"' for column in columns)
                source_query = f'SELECT {quoted_columns} FROM "{table}"'
                if "id" in columns:
                    source_query += ' ORDER BY "id"'
                insert_query = (
                    f'INSERT INTO "{table}" ({quoted_columns}) VALUES '
                    f'({", ".join("?" for _ in columns)})'
                )
                table_count = 0
                for row in source.execute(source_query):
                    target.execute(insert_query, tuple(row[column] for column in columns))
                    table_count += 1
                if target.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] != table_count:
                    raise SystemExit(f"Row count mismatch for {table}.")
                copied_total += table_count

                if "id" in columns:
                    sequence = target.execute(
                        "SELECT pg_get_serial_sequence(?, 'id')", (table,)
                    ).fetchone()[0]
                    maximum = target.execute(f'SELECT MAX("id") FROM "{table}"').fetchone()[0]
                    if sequence and maximum is not None:
                        target.execute("SELECT setval(?::regclass, ?, true)", (sequence, maximum))
                print(f"{table}: copied {table_count} rows")
            target.commit()
            print(f"Migration finished; copied {copied_total} rows total.")


if __name__ == "__main__":
    migrate()
