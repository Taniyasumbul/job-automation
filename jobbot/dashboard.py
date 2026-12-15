"""Read and update the local dashboard state through the existing pipeline."""
import json
import re
from dataclasses import asdict
import sys
from contextlib import closing
from pydantic import ValidationError

from . import db, jd_scorer, pipeline, resume_parser, sources, tracker
from .settings import ApplicationDetails, Settings, contact_signature, load_settings, save_settings
from .locations import SearchArea, resolve_area
from .profile import profile_from_candidate


def snapshot():
    from .approved_submit import can_auto_submit
    from .automation import hands_off_boards
    from .career_watcher import BROWSER_AVAILABLE
    try:
        profile = resume_parser.ensure_current_profile()
    except FileNotFoundError:
        profile = None
    settings = load_settings()
    area = resolve_area(profile, settings) if profile else SearchArea((), "unset", False)
    applicant = profile_from_candidate(profile, settings) if profile else None
    fresh = set(pipeline.last_search_ids() or [])
    eligible = set(json.loads(pipeline.CURRENT_MATCHES.read_text())) if pipeline.CURRENT_MATCHES.exists() else fresh
    with closing(db.conn()) as connection:
        discovered = connection.execute("SELECT count(*) FROM jobs").fetchone()[0]
        rows = connection.execute(
            "SELECT id, title, company, location, remote, url, apply_url, CASE WHEN verdict = 'eligible' AND score >= 85 THEN description ELSE '' END AS description, score, verdict, reason, status, matched, missing, work_mode AS listed_mode, application_notes.note AS application_note "
            "FROM jobs LEFT JOIN job_modes ON jobs.id = job_modes.job_id LEFT JOIN application_notes ON jobs.id = application_notes.job_id "
            "WHERE status NOT IN ('new','filtered') "
            "OR (verdict = 'eligible' AND id IN (SELECT value FROM json_each(?))) "
            "ORDER BY score DESC NULLS LAST, first_seen DESC",
            (json.dumps(list(eligible)),),
        ).fetchall()
    jobs = []
    for row in rows:
        qualifies = (
            applicant is not None and row["id"] in eligible and row["verdict"] == "eligible"
            and not jd_scorer.is_seniority_mismatch(row["title"], applicant)
            and area.accepts(row["location"] or "", bool(row["remote"]))
        )
        if not qualifies and row["status"] in {"new", "filtered"}:
            continue
        job = dict(row)
        for field in ("matched", "missing"):
            job[field] = json.loads(job[field] or "[]")
        job["eligible"] = qualifies
        job["tracked"] = row["status"] in tracker.TRACKED_STATUSES
        job["auto_submit_available"] = BROWSER_AVAILABLE and qualifies and can_auto_submit(row, applicant)
        job.pop("description")
        job.pop("apply_url")
        job["fresh"] = job["id"] in fresh
        job["projects"] = [project.name for project in (profile.projects if profile else []) if
                           any(jd_scorer.mentions(" ".join(project.tech_stack + project.bullets), term)
                               for term in job["matched"])][:3]
        job["portal"] = row["id"].startswith("y4w:")
        title = job["title"]
        job["role_type"] = "Internship" if re.search(r"\bintern(?:ship)?\b", title, re.I) else (
            "Early career" if jd_scorer.EARLY_CAREER.search(title) else "Other eligible")
        location = job["location"] or ""
        listed_mode = re.sub(r"[-_ ]", "", (job.pop("listed_mode") or "").casefold())
        modes = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "Onsite"}
        job["work_mode"] = modes.get(listed_mode) or ("Hybrid" if re.search(r"\bhybrid\b", location, re.I) else (
            "Remote" if job["remote"] or re.search(r"\bremote\b", location, re.I) else
            "Onsite" if re.search(r"\bon[- ]?site\b|\bin office\b", location, re.I) else "Unspecified"))
        jobs.append(job)
    contact = profile.contact if profile else resume_parser.Contact(name="")
    first, _, last = contact.name.partition(" ")
    digest = profile.resume_sha256 if profile else ""
    return {
        "application": {
            "signature": contact_signature(settings, digest),
            "defaults": {"first_name": first, "last_name": last, "email": contact.email,
                         "phone": contact.phone, "current_location": contact.location,
                         "linkedin": contact.linkedin, "github": contact.github, "portfolio": contact.portfolio},
        },
        "candidate": {
            "name": contact.name,
            "tier": profile.experience_tier,
            "graduation": profile.graduation_timeline,
            "roles": profile.target_role_titles,
            "skills": profile.core_languages + profile.frameworks_tools,
        } if profile else None,
        "settings": settings.model_dump(),
        "hands_off_boards": hands_off_boards() if BROWSER_AVAILABLE else [],
        "browser_available": BROWSER_AVAILABLE,
        "resume_sha256": digest,
        "search_area": asdict(area),
        "companies": len(sources.active_companies()),
        "discovered": discovered,
        "jobs": jobs,
    }


def main(args):
    if not args:
        print(json.dumps(snapshot()))
        return
    if args == ["csv"]:
        print(tracker.export_applications().read_text(), end="")
        return
    if len(args) == 2 and args[0] == "add-company":
        from .discover_boards import add_by_name
        print(add_by_name(args[1]))
        return
    if args == ["require-application-details"]:
        from .settings import require_application_settings
        require_application_settings()
        return
    if args == ["application-details"]:
        try:
            details = ApplicationDetails.model_validate_json(sys.stdin.read())
        except ValidationError as error:
            field = error.errors(include_input=False)[0]["loc"][-1:]
            message = {
                ("email",): "Enter a valid application email.",
                ("phone",): "Enter a valid application phone number with its country code.",
                ("first_name",): "Enter your first name (up to 100 characters).",
                ("earliest_start_date",): "Choose a valid earliest start date.",
            }.get(field, "Check the application details and shorten any long entries.")
            print(json.dumps({"error": message, "status": 422}))
            return
        try:
            profile = resume_parser.ensure_current_profile()
        except FileNotFoundError:
            print(json.dumps({"error": "Upload your PDF with Save for automation checked before saving application details.", "status": 409}))
            return
        settings = load_settings()
        for key in ("work_authorization", "sponsorship_required", "earliest_start_date"):
            setattr(settings, key, getattr(details, key))
        settings.application_contact = details.contact
        settings.application_resume_sha256 = profile.resume_sha256
        save_settings(settings)
        print(json.dumps({"message": "Application details confirmed."}))
        return
    if args == ["settings"]:
        settings = Settings.model_validate_json(sys.stdin.read())
        confirmed = load_settings()
        settings.application_contact = confirmed.application_contact
        settings.application_resume_sha256 = confirmed.application_resume_sha256
        for key in ("work_authorization", "sponsorship_required", "earliest_start_date"):
            setattr(settings, key, getattr(confirmed, key))
        save_settings(settings)
        return
    job_id, status = args
    if status not in db.STATUSES or db.get(job_id) is None:
        raise SystemExit("Unknown job or invalid status.")
    if status in {"new", "skipped"}:
        if not db.change_review_status(job_id, status):
            raise SystemExit("This application cannot be moved back to the review queue.")
    else:
        db.set_status(job_id, status)
    tracker.export_applications()


if __name__ == "__main__":
    arguments = sys.argv[1:]
    try:
        main(arguments)
    finally:
        if arguments and arguments != ["csv"]:
            from . import workspace_store

            workspace_store.save()
