"""Monitor career boards and maintain a bounded local application review queue."""
import json
import os
import re
import signal
from threading import Event

from . import career_watcher, db, pipeline, resume_parser, sources, workspace_store
from .profile import load_profile
from .settings import contact_signature, require_application_settings
from .tailor_engine import make_materials

SCAN_INTERVAL_MINUTES = 60
MAX_READY = 5
HANDS_OFF_SCORE = 90
HANDS_OFF_LIMIT = 3
SUPPORTED_BOARD_KEYS = {"greenhouse": "gh", "lever": "lv", "ashby": "as"}
ENTRY_TITLE = re.compile(
    r"\b(?:intern(?:ship)?|new[- ]?grad(?:uate)?|early[- ]career|entry[- ]level|"
    r"fresher|junior|graduate trainee|graduate engineer trainee)\b", re.I
)
ENTRY_DESCRIPTION = re.compile(
    r"\b(?:0\s*[-–]\s*1\s+years?\b|no (?:prior )?experience required\b|"
    r"(?:open to|designed for|eligible for) (?:recent graduates?|freshers?)\b)", re.I
)


def confirmed_early_career(row):
    return bool(ENTRY_TITLE.search(row["title"]) or ENTRY_DESCRIPTION.search(row["description"] or ""))


def prepare_current_matches(profile, stopped, progress=print):
    """Render only local PDFs and leave each application at materials_ready."""
    if not career_watcher.BROWSER_AVAILABLE:
        progress("Tailored resume PDFs are not prepared on the hosted plan; apply from each match's employer link.")
        return 0
    ids = json.loads(pipeline.CURRENT_MATCHES.read_text()) if pipeline.CURRENT_MATCHES.exists() else []
    rows = db.scored(ids=ids)
    queued = sum(row["status"] == "materials_ready" and row["verdict"] == "eligible" for row in rows)
    slots = max(0, MAX_READY - queued)
    if not slots:
        progress(f"Review queue is full ({MAX_READY} ready).")
        return 0
    prepared = 0
    attempts = 0
    for row in rows:
        if stopped() or prepared >= slots or attempts >= MAX_READY:
            break
        if row["status"] != "new" or row["verdict"] != "eligible":
            continue
        if profile.seniority == "intern_or_new_grad" and not confirmed_early_career(row):
            continue
        attempts += 1
        try:
            make_materials(row["id"], profile)
            prepared += 1
            progress(f"Ready for review: {row['title']} · {row['company']}")
        except Exception as exc:
            progress(f"Could not prepare {row['company']} · {row['title']}: {str(exc).splitlines()[0]}")
    return prepared


def hands_off_boards():
    return sorted(
        [
            {"key": f"{SUPPORTED_BOARD_KEYS[board['ats']]}:{board['slug']}", "company": board["name"]}
            for board in sources.active_companies()
            if board.get("ats") in SUPPORTED_BOARD_KEYS and board.get("slug")
        ],
        key=lambda board: board["company"].casefold(),
    )


def validate_hands_off(approval):
    if not isinstance(approval, dict):
        raise ValueError("Approve supported employers before starting hands-off automation.")
    boards = approval.get("boards")
    if not isinstance(boards, list) or not 1 <= len(boards) <= 10:
        raise ValueError("Select one to ten employers.")
    available = {board["key"]: board["company"] for board in hands_off_boards()}
    allowed = {}
    for item in boards:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise ValueError("Invalid employer selection.")
        key, company = item["key"], item.get("company")
        if key in allowed or key not in available or available[key] != company:
            raise ValueError("An approved board changed or is no longer available.")
        allowed[key] = company
    digest = resume_parser.ensure_current_profile().resume_sha256
    if digest != approval.get("resumeSha256"):
        raise ValueError("Your resume changed. Review the authorization again.")
    if contact_signature(require_application_settings(), digest) != approval.get("contactSignature"):
        raise ValueError("Application details changed. Review the authorization again.")
    return allowed


def apply_current_matches(profile, approval, attempted, stopped, progress=print):
    from .approved_submit import can_auto_submit, run_approved_batch

    allowed = validate_hands_off(approval)
    remaining = max(0, HANDS_OFF_LIMIT - len(attempted))
    if not remaining:
        progress(f"Hands-off limit reached ({HANDS_OFF_LIMIT} attempts this session).")
        return
    ids = json.loads(pipeline.CURRENT_MATCHES.read_text()) if pipeline.CURRENT_MATCHES.exists() else []
    rows = db.scored(min_score=HANDS_OFF_SCORE, ids=ids)
    postings = []
    for row in rows:
        job_id = row["id"]
        owner = allowed.get(job_id.rsplit(":", 1)[0])
        if owner != row["company"] or job_id in attempted or not can_auto_submit(row, profile):
            continue
        postings.append({"jobId": job_id, "company": owner, "title": row["title"]})
        if len(postings) >= remaining:
            break
    if not postings:
        progress("No eligible 90%+ openings at approved employers in this scan.")
        return
    for posting in postings:
        if stopped():
            break
        attempted.add(posting["jobId"])
        run_approved_batch([posting], progress=progress, stopped=stopped,
                           resume_sha256=approval["resumeSha256"], minimum_score=HANDS_OFF_SCORE)


def run_continuous(interval_minutes=SCAN_INTERVAL_MINUTES, *, supervised=False, hands_off=None):
    if interval_minutes < 1:
        raise ValueError("Choose an interval of at least one minute.")
    stop = Event()
    parent = os.getppid()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    def stopped():
        return stop.is_set() or (supervised and os.getppid() != parent)

    def progress(message):
        print(message, flush=True)

    attempted = set()
    if hands_off is not None:
        allowed = validate_hands_off(hands_off)
        progress("Hands-off automation started for: " + ", ".join(allowed.values()))
    else:
        progress("Automation started. Resume PDFs are prepared locally for review.")
    initial = load_profile()
    if initial and hands_off is None:
        prepare_current_matches(initial, stopped, progress)
    while not stopped():
        try:
            profile = load_profile()
            if not profile:
                progress("Waiting for a resume PDF.")
            else:
                stats = pipeline.run_search(profile, progress=progress, cancelled=stopped)
                if stats.get("cancelled"):
                    break
                progress(f"Scan complete: {stats['matching']} matches, {stats['fresh']} fresh.")
                if not stopped():
                    if hands_off is not None:
                        apply_current_matches(profile, hands_off, attempted, stopped, progress)
                    else:
                        prepared = prepare_current_matches(profile, stopped, progress)
                        progress(f"{prepared} new applications prepared for review.")
        except Exception as exc:
            progress(f"Cycle paused: {str(exc).splitlines()[0]}")
        workspace_store.save()
        if not stopped():
            progress(f"Next scan in {interval_minutes} minutes.")
            for _ in range(interval_minutes * 12):
                if stop.wait(5) or stopped():
                    break
    progress("Automation stopped.")
