"""Keep account workspaces in PostgreSQL so they survive hosted restarts and redeploys.

Hosted instances use an ephemeral disk. The files that define a visitor's automation workspace
(resume, settings, profile, current matches) and the job rows that the workspace actually shows
(matches and tracked applications) are copied to PostgreSQL after each change, and copied back
into an empty workspace directory before the first command runs after a restart.
"""
import gzip
import json
import os
import re
import sys
import time
from contextlib import closing

from . import accounts
from .resume_parser import DATA_DIR, SHARED_DATA_DIR

FILES = ("resume.pdf", "candidate_profile.json", "config.json", "current_matches.json",
         "last_search.json", "scan_sources.json")
JOBS = "jobs.json.gz"
SCHEMA = ("CREATE TABLE IF NOT EXISTS workspace_files (workspace TEXT NOT NULL, name TEXT NOT NULL, "
          "content BYTEA NOT NULL, updated BIGINT NOT NULL, PRIMARY KEY (workspace, name))")


def enabled() -> bool:
    return bool(accounts.DATABASE_URL) and DATA_DIR.resolve() != SHARED_DATA_DIR.resolve() \
        and re.fullmatch(r"[0-9a-f]{64}", DATA_DIR.name) is not None


def _connect():
    import psycopg

    connection = psycopg.connect(accounts.DATABASE_URL, connect_timeout=8, autocommit=True, prepare_threshold=None)
    if connection.execute("SELECT to_regclass('workspace_files')").fetchone()[0] is None:
        with connection.transaction():
            connection.execute("SELECT pg_advisory_xact_lock(719842014)")
            connection.execute(SCHEMA)
    return connection


def _export_jobs() -> bytes | None:
    from . import db

    if not db.DB_PATH.exists():
        return None
    current = DATA_DIR / "current_matches.json"
    ids = json.loads(current.read_text()) if current.exists() else []
    with closing(db.conn()) as connection:
        rows = connection.execute(
            "SELECT * FROM jobs WHERE status NOT IN ('new','filtered') OR id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),)).fetchall()
        kept = [row["id"] for row in rows]
        def related(table, key):
            return [dict(row) for row in connection.execute(
                f"SELECT * FROM {table} WHERE {key} IN (SELECT value FROM json_each(?))", (json.dumps(kept),))]
        data = {
            "jobs": [dict(row) for row in rows],
            "job_modes": related("job_modes", "job_id"),
            "application_notes": related("application_notes", "job_id"),
            "discovered_jobs": [dict(row) for row in connection.execute("SELECT * FROM discovered_jobs")],
        }
    return gzip.compress(json.dumps(data).encode())


def _import_jobs(content: bytes):
    from . import db

    data = json.loads(gzip.decompress(content))
    with closing(db.conn()) as connection, connection:
        for table, rows in data.items():
            if table not in {"jobs", "job_modes", "application_notes", "discovered_jobs"} or not rows:
                continue
            columns = list(rows[0])
            if not all(re.fullmatch(r"[a-z_]+", column) for column in columns):
                continue
            connection.executemany(
                f"INSERT OR IGNORE INTO {table} ({','.join(columns)}) VALUES ({','.join('?' * len(columns))})",
                [tuple(row.get(column) for column in columns) for row in rows])


def save():
    """Copy the workspace to PostgreSQL. Failures are reported but never break the caller."""
    # Never overwrite stored data from a workspace that was not first restored from it.
    if not enabled() or not (DATA_DIR / ".restored").exists():
        return
    try:
        items = [(name, (DATA_DIR / name).read_bytes()) for name in FILES if (DATA_DIR / name).is_file()]
        jobs = _export_jobs()
        if jobs is not None:
            items.append((JOBS, jobs))
        now = int(time.time())
        with closing(_connect()) as connection, connection.transaction():
            for name, content in items:
                connection.execute(
                    "INSERT INTO workspace_files VALUES (%s, %s, %s, %s) ON CONFLICT (workspace, name) "
                    "DO UPDATE SET content = excluded.content, updated = excluded.updated",
                    (DATA_DIR.name, name, content, now))
            missing = [name for name in FILES if not (DATA_DIR / name).is_file()]
            if missing:
                connection.execute("DELETE FROM workspace_files WHERE workspace = %s AND name = ANY(%s)",
                                   (DATA_DIR.name, missing))
    except Exception as error:
        print(f"Could not save the workspace: {type(error).__name__}", file=sys.stderr, flush=True)


def restore():
    """Fill a fresh workspace directory from PostgreSQL without overwriting local files."""
    if not enabled() or (DATA_DIR / ".restored").exists():
        return
    with closing(_connect()) as connection:
        rows = connection.execute("SELECT name, content FROM workspace_files WHERE workspace = %s",
                                  (DATA_DIR.name,)).fetchall()
    os.umask(0o077)
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, content in rows:
        if name == JOBS:
            _import_jobs(bytes(content))
        elif name in FILES and not (DATA_DIR / name).exists():
            temporary = DATA_DIR / f".{name}.restoring"
            temporary.write_bytes(bytes(content))
            temporary.replace(DATA_DIR / name)
    (DATA_DIR / ".restored").touch()


if __name__ == "__main__":
    {"save": save, "restore": restore}[sys.argv[1]]()
