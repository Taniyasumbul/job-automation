"""SQLite tracker: every job seen, its fit score and application status."""
import json
import sqlite3
from datetime import datetime

from .resume_parser import DATA_DIR

DB_PATH = DATA_DIR / "jobs.db"
STATUSES = ["new", "materials_ready", "form_opened", "needs_manual_review", "submission_unconfirmed", "applied", "interview", "rejected", "offer", "skipped", "filtered"]


def conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, company TEXT, title TEXT, location TEXT, remote INTEGER,
        url TEXT, apply_url TEXT, description TEXT, posted TEXT, first_seen TEXT,
        score INTEGER, verdict TEXT, reason TEXT, matched TEXT, missing TEXT,
        status TEXT DEFAULT 'new', materials_dir TEXT, updated TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS discovered_jobs (
        job_id TEXT PRIMARY KEY, first_matched_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS job_modes (
        job_id TEXT PRIMARY KEY, work_mode TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS application_notes (
        job_id TEXT PRIMARY KEY, note TEXT NOT NULL)""")
    return c


def upsert_jobs(jobs) -> int:
    """Insert jobs not seen before. Returns how many were new."""
    now = datetime.now().isoformat(timespec="seconds")
    jobs = list(jobs)
    with conn() as c:
        inserted = c.executemany(
            "INSERT OR IGNORE INTO jobs (id,company,title,location,remote,url,apply_url,description,posted,first_seen,updated)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(j.id, j.company, j.title, j.location, int(j.remote), j.url, j.apply_url, j.description, j.posted, now, now)
             for j in jobs])
        c.executemany("INSERT OR REPLACE INTO job_modes VALUES (?,?)",
                      [(job.id, job.work_mode) for job in jobs if job.work_mode])
        return inserted.rowcount


def unscored(ids: list[str]) -> list[sqlite3.Row]:
    if not ids:
        return []
    with conn() as c:
        q = ",".join("?" * len(ids))
        return c.execute(f"SELECT * FROM jobs WHERE score IS NULL AND id IN ({q})", ids).fetchall()


def set_score(job_id, score, verdict, reason, matched, missing):
    with conn() as c:
        c.execute("UPDATE jobs SET score=?, verdict=?, reason=?, matched=?, missing=?, updated=? WHERE id=?",
                  (score, verdict, reason, json.dumps(matched), json.dumps(missing),
                   datetime.now().isoformat(timespec="seconds"), job_id))


def set_status(job_id, status, materials_dir=None):
    with conn() as c:
        if materials_dir:
            c.execute("UPDATE jobs SET status=?, materials_dir=?, updated=? WHERE id=?",
                      (status, materials_dir, datetime.now().isoformat(timespec="seconds"), job_id))
        else:
            c.execute("UPDATE jobs SET status=?, updated=? WHERE id=?",
                      (status, datetime.now().isoformat(timespec="seconds"), job_id))


def change_review_status(job_id, status):
    with conn() as connection:
        return connection.execute(
            "UPDATE jobs SET status=?, updated=? WHERE id=? "
            "AND (? != 'new' OR verdict='eligible') "
            "AND status IN ('new','materials_ready','needs_manual_review','skipped')",
            (status, datetime.now().isoformat(timespec="seconds"), job_id, status),
        ).rowcount == 1


def get(job_id):
    with conn() as c:
        return c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def scored(min_score=0, ids: list[str] | None = None):
    with conn() as c:
        rows = c.execute("SELECT * FROM jobs WHERE score IS NOT NULL AND score >= ? ORDER BY score DESC, first_seen DESC",
                         (min_score,)).fetchall()
    if ids is not None:
        keep = set(ids)
        rows = [r for r in rows if r["id"] in keep]
    return rows


def reset_scores():
    with conn() as c:
        c.execute("UPDATE jobs SET score=NULL, verdict=NULL, reason=NULL, matched=NULL, missing=NULL WHERE status='new'")


def set_description(job_id, description):
    with conn() as c:
        c.execute("UPDATE jobs SET description=? WHERE id=?", (description, job_id))



def set_filter_status(job_id, eligible):
    with conn() as c:
        if eligible:
            c.execute("UPDATE jobs SET status='new' WHERE id=? AND status='filtered'", (job_id,))
        else:
            c.execute("UPDATE jobs SET status='filtered' WHERE id=? AND status='new'", (job_id,))



def set_materials(job_id, directory):
    with conn() as c:
        c.execute(
            "UPDATE jobs SET materials_dir=?, status=CASE WHEN status='new' THEN 'materials_ready' ELSE status END, "
            "updated=? WHERE id=?",
            (directory, datetime.now().isoformat(timespec="seconds"), job_id),
        )



def publish_new_matches(ids):
    """Register the first matching scan atomically and keep stable source IDs."""
    now = datetime.now().isoformat(timespec="seconds")
    fresh = []
    with conn() as connection:
        for job_id in dict.fromkeys(ids):
            if connection.execute(
                "INSERT OR IGNORE INTO discovered_jobs (job_id, first_matched_at) VALUES (?, ?)",
                (job_id, now),
            ).rowcount:
                fresh.append(job_id)
    return fresh


def set_listing_location(job_id, location, remote):
    with conn() as connection:
        connection.execute("UPDATE jobs SET location=?, remote=? WHERE id=?", (location, int(remote), job_id))



def claim_submission(job_id):
    """Persist an attempt before the irreversible action, including on timeout."""
    with conn() as connection:
        return connection.execute(
            "UPDATE jobs SET status='submission_unconfirmed', updated=? "
            "WHERE id=? AND status IN ('new','materials_ready') AND verdict='eligible'",
            (datetime.now().isoformat(timespec="seconds"), job_id),
        ).rowcount == 1



def mark_manual_review(job_id, note):
    with conn() as connection:
        changed = connection.execute(
            "UPDATE jobs SET status='needs_manual_review', updated=? "
            "WHERE id=? AND status IN ('new','materials_ready')",
            (datetime.now().isoformat(timespec="seconds"), job_id),
        ).rowcount
        if changed:
            connection.execute("INSERT OR REPLACE INTO application_notes VALUES (?,?)", (job_id, note))


def set_application_note(job_id, note):
    with conn() as connection:
        connection.execute("INSERT OR REPLACE INTO application_notes VALUES (?,?)", (job_id, note))
