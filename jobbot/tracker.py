"""Export the SQLite tracker for review in a spreadsheet."""
import csv
import tempfile
from pathlib import Path

from . import db
from .career_watcher import ats_type


TRACKED_STATUSES = (
    "form_opened", "needs_manual_review", "submission_unconfirmed", "applied",
    "interview", "rejected", "offer",
)


def export_applications():
    path = db.DB_PATH.with_name("applications.csv")
    with db.conn() as conn:
        placeholders = ",".join("?" for _ in TRACKED_STATUSES)
        rows = conn.execute(
            "SELECT jobs.*, application_notes.note AS submission_note FROM jobs "
            "LEFT JOIN application_notes ON jobs.id = application_notes.job_id "
            f"WHERE jobs.status IN ({placeholders}) ORDER BY jobs.updated DESC, jobs.id",
            TRACKED_STATUSES,
        ).fetchall()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        writer = csv.writer(output)
        writer.writerow(["Date", "Company", "Role", "URL", "ATS Type", "Match Score", "Tailored Resume Path", "Status", "Notes"])
        for row in rows:
            materials = Path(row["materials_dir"]) if row["materials_dir"] else None
            resume = next(materials.glob("*_Resume.pdf"), "") if materials else ""
            cells = [row["updated"] or row["first_seen"], row["company"], row["title"], row["url"],
                     ats_type(row["apply_url"] or row["url"]), row["score"],
                     str(resume), row["status"], " | ".join(filter(None, (row["reason"], row["submission_note"]))) ]
            writer.writerow(["'" + cell if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@")) else cell
                             for cell in cells])
    tmp.replace(path)
    return path
