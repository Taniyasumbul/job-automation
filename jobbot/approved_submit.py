"""Submit one explicitly approved application on a supported employer board."""
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


from . import auto_apply, db, jd_scorer, resume_parser, tracker
from .automation import confirmed_early_career
from .profile import load_profile
from .settings import contact_signature, load_settings, require_application_settings
from .tailor_engine import make_materials

MINIMUM_SCORE = 85
SUBMIT_NAME = re.compile(r"^(submit(?: application)?|send application)$", re.I)


def approved_destination(job_id, url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    parts = job_id.split(":")
    if len(parts) != 3 or parsed.scheme != "https" or parsed.username or parsed.password or port:
        return False
    kind, slug, identifier = parts
    host = parsed.hostname
    path = parsed.path.strip("/").split("/")
    if kind == "gh" and host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        return path == [slug, "jobs", identifier] or (
            path == ["embed", "job_app"] and parse_qs(parsed.query).get("token") == [identifier]
            and parse_qs(parsed.query).get("for") == [slug]
        )
    if kind == "lv" and host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        return path == [slug, identifier, "apply"]
    if kind == "as" and host == "jobs.ashbyhq.com":
        return path in ([slug, identifier], [slug, identifier, "application"])
    return False


def can_auto_submit(row, profile=None):
    if row is None or row["status"] not in {"new", "materials_ready"}:
        return False
    if row["verdict"] != "eligible" or (row["score"] or 0) < MINIMUM_SCORE or json.loads(row["missing"] or "[]"):
        return False
    if profile is None or profile.seniority == "intern_or_new_grad":
        if not confirmed_early_career(row):
            return False
    return approved_destination(row["id"], row["apply_url"] or "")


def ready_submit_control(page, log, email):
    """Require exactly one identifiable native submit control on the filled form."""
    if any(message.startswith("Review") for message in log):
        return None
    if not any(message.startswith("uploaded resume ") for message in log):
        return None
    if page.locator('iframe[src*="captcha"]:visible, [id*="captcha"]:visible').count():
        return None
    controls = page.get_by_role("button", name=SUBMIT_NAME).and_(
        page.locator('button[type="submit"], form button:not([type]), input[type="submit"]')
    )
    visible = [control for control in controls.all() if control.is_visible() and control.is_enabled()]
    if len(visible) != 1:
        return None
    control = visible[0]
    verified = control.evaluate(
        """(el, email) => {
          const form = el.form;
          if (!form || !email || !form.checkValidity()) return false;
          const target = new URL(el.getAttribute("formaction") || form.getAttribute("action") || location.href, location.href);
          const posting = new URL(location.href);
          const samePosting = target.pathname === posting.pathname && target.search === posting.search;
          const postingId = posting.searchParams.get("token") ||
            posting.pathname.split("/").filter(part => part && part !== "apply" && part !== "application").at(-1);
          const addressesPosting = postingId && target.pathname.split("/").includes(postingId);
          const authorized = target.origin === posting.origin && (samePosting || addressesPosting);
          const matchedEmail = Array.from(form.querySelectorAll('input[type="email"], input[autocomplete="email"]'))
            .some(input => input.value.trim().toLowerCase() === email.trim().toLowerCase());
          const resume = Array.from(form.querySelectorAll('input[type="file"]'))
            .some(input => Array.from(input.files || []).some(file => /_Resume[.]pdf$/i.test(file.name)));
          const requiredCustom = form.querySelector('[aria-required="true"]:not(input):not(select):not(textarea)');
          return authorized && matchedEmail && resume && !requiredCustom;
        }""",
        email,
    )
    return control if verified else None


def submit_approved(approval, *, require_prepared=False, stopped=lambda: False, resume_sha256=None, minimum_score=MINIMUM_SCORE):
    settings = require_application_settings()
    current_resume = resume_parser.ensure_current_profile().resume_sha256
    signature = contact_signature(settings, current_resume)

    def cancelled():
        if stopped():
            return True
        digest = resume_parser.ensure_current_profile().resume_sha256
        return (resume_sha256 is not None and digest != resume_sha256) or contact_signature(load_settings(), digest) != signature

    if cancelled():
        return "skipped", "The automation stopped or the authorized resume changed."
    job_id = approval.get("jobId", "")
    row = db.get(job_id)
    profile = load_profile()
    if row and row["status"] in {"applied", "submission_unconfirmed", "interview", "offer"}:
        raise ValueError("An application was already sent or may have been sent. Check the tracker.")
    if not can_auto_submit(row, profile) or not profile:
        raise ValueError("This opening needs manual review.")
    if require_prepared and row["status"] != "materials_ready":
        raise ValueError("Wait until background preparation has finished this resume.")
    if row["company"] != approval.get("company") or row["title"] != approval.get("title"):
        raise ValueError("The posting changed. Review it again before approving.")
    latest_fit = jd_scorer.assess(row["title"], row["description"] or "", profile)
    if latest_fit.hard_mismatch or latest_fit.score < minimum_score or latest_fit.missing:
        raise ValueError("Resume fit changed. Review the job before applying.")
    profile = profile.model_copy(update=settings.application_contact.model_dump())
    materials = Path(make_materials(job_id, profile))
    values = auto_apply._values(row, profile, materials, settings)
    from playwright.sync_api import sync_playwright  # Deferred: only browser sessions need it.

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(str(auto_apply.BROWSER_PROFILE), headless=resume_parser.DATA_DIR != resume_parser.SHARED_DATA_DIR)
        try:
            page = context.new_page()
            page.goto(row["apply_url"], wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(1200)
            if not approved_destination(job_id, page.url):
                return "review", "The application redirected to a different destination."
            if page.locator('iframe[src*="captcha"]:visible, [id*="captcha"]:visible').count():
                return "review", "The employer requires CAPTCHA."
            forms = [
                form for form in page.locator("form").all()
                if form.is_visible() and form.locator('input[type="email"], input[autocomplete="email"]').count()
                and form.locator('input[type="file"]').count()
            ]
            if len(forms) != 1:
                return "review", "A single supported application form could not be identified."
            if cancelled():
                return "skipped", "The automation stopped or the authorized resume changed."
            log = auto_apply.fill(page, values, application_form=forms[0])
            for line in log:
                print(line, flush=True)
            control = ready_submit_control(page, log, values["email"])
            if control is None or not approved_destination(job_id, page.url):
                questions = [line for line in log if line.startswith("Review")]
                return "review", "; ".join(questions[:4]) or "The submit action or form completeness could not be verified."
            if cancelled():
                return "skipped", "The automation stopped or the authorized resume changed."
            if not db.claim_submission(job_id):
                return "skipped", "This application already has an attempt or is under review."
            tracker.export_applications()
            control.click(timeout=5000)
            deadline = time.monotonic() + 22
            while time.monotonic() < deadline and not page.is_closed():
                headers = page.get_by_role("heading").or_(page.get_by_role("alert")).all_inner_texts()
                if (urlsplit(page.url).hostname == urlsplit(row["apply_url"]).hostname
                    and any(auto_apply.CONFIRMATION.search(text.strip()) for text in headers)):
                    db.set_status(job_id, "applied")
                    tracker.export_applications()
                    return "applied", "Employer confirmed submission."
                page.wait_for_timeout(850)
            return "unconfirmed", "The employer did not display a confirmation. No retry was attempted."
        finally:
            context.close()



def run_approved_batch(postings, *, require_prepared=False, progress=print, stopped=lambda: False, resume_sha256=None, minimum_score=MINIMUM_SCORE):
    """Apply once to each explicitly approved posting, in order."""
    if not isinstance(postings, list) or not 1 <= len(postings) <= 10:
        raise ValueError("Approve between one and ten postings for a batch.")
    if any(not isinstance(item, dict) or not isinstance(item.get("jobId"), str) for item in postings):
        raise ValueError("Every approval must identify a posting.")
    if len({item["jobId"] for item in postings}) != len(postings):
        raise ValueError("A posting can only be approved once per batch.")

    counts = {"applied": 0, "review": 0, "unconfirmed": 0, "skipped": 0}
    for index, item in enumerate(postings, 1):
        job_id = item["jobId"]
        progress(f"Applying {index}/{len(postings)} · {item.get('company', '')} · {item.get('title', '')}")
        try:
            outcome, note = submit_approved(item, require_prepared=require_prepared, stopped=stopped,
                                            resume_sha256=resume_sha256, minimum_score=minimum_score)
        except Exception as error:
            row = db.get(job_id)
            outcome = "unconfirmed" if row and row["status"] == "submission_unconfirmed" else "skipped"
            note = str(error).splitlines()[0] if str(error) else "The application could not be processed."
        if outcome == "review":
            db.mark_manual_review(job_id, note)
            tracker.export_applications()
        elif outcome in {"applied", "unconfirmed"}:
            db.set_application_note(job_id, note)
            tracker.export_applications()
        counts[outcome] += 1
        progress(f"{item.get('company', '')} · {outcome}: {note}")
    progress(
        f"Batch complete · {counts['applied']} applied · {counts['review']} need review · "
        f"{counts['unconfirmed']} unconfirmed · {counts['skipped']} skipped"
    )
    return counts
