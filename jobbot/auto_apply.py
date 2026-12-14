"""Open a job's application form in a real browser and pre-fill it. NEVER submits: the candidate reviews and clicks Submit.

Usage: python -m jobbot.apply JOB_ID [--check]
  --check  headless dry run: fill, save a screenshot, close (for testing). Still never submits.
"""
import json
import re
import random
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from datetime import datetime


from . import db, resume_parser, tracker
from .llm import ROOT
from .profile import load_profile
from .settings import load_settings, require_application_settings

BROWSER_PROFILE = resume_parser.DATA_DIR / "browser-profile"

# (regex on the field's label/name, profile value key) - first match wins
TEXT_FIELDS = [
    (r"first and last|full.?name|legal name|^name\b|\byour name", "full_name"),
    (r"first.?name|given.?name|preferred.?first", "first_name"),
    (r"last.?name|family.?name|surname", "last_name"),
    (r"e-?mail", "email"),
    (r"phone|mobile", "phone"),
    (r"linkedin", "linkedin"),
    (r"github", "github"),
    (r"portfolio|website|personal (site|url)", "portfolio"),
    (r"current (location|city)|^location\b|^city\b", "current_location"),
    (r"current (company|employer)|^company\b", "current_company"),
    (r"^school(?: name)?$|^university(?: name)?$|^college(?: name)?$", "school"),
    (r"^field of study$|^major$", "major"),
    (r"^degree$|^degree type$", "degree"),
    (r"^expected graduation date$|^graduation date$", "graduation_date"),
    (r"^(?:expected )?graduation year$", "graduation_year"),
    (r"^(?:current )?(?:job title|position title)$", "current_title"),
    (r"^(?:current )?(?:employment|job) start date$", "current_start"),
    (r"^(?:current )?(?:responsibilities|role description)$", "current_responsibilities"),
    (r"^(?:earliest )?(?:available )?start date$", "start_date"),
    (r"^work authorization(?: status)?[?* ]*$", "work_authorization"),
    (r"^(?:will you )?(?:now or in the future )?(?:require|need) (?:visa )?sponsorship[?* ]*$", "sponsorship"),
]
LONG_FIELDS = [
    (r"relevant project|why .*(good fit|qualified)|fit for (the|this) role", "why_role"),
    (r"cover.?letter", "cover_letter"),
    (r"why .*(join|work|interested|excite)|interest(ed)? in (this|our|the) (company|role)|why do you want", "why_company"),
]
BANNER = """(() => { const d=document.createElement('div');
 d.textContent='Pre-filled by job-automation. Check every field, answer the remaining questions, then click Submit yourself.';
 Object.assign(d.style,{position:'fixed',bottom:'12px',left:'12px',right:'12px',zIndex:2147483647,background:'#111',
 color:'#fff',padding:'10px 14px',borderRadius:'8px',font:'14px -apple-system,Arial',boxShadow:'0 4px 16px #0005'});
 d.onclick=()=>d.remove(); document.body.appendChild(d); })()"""
DESCRIBE = """e => { let lab=''; if (e.id) { const l=document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l) lab=l.innerText; }
 if (!lab) { const l=e.closest('label'); if (l) lab=l.innerText; }
 if (!lab) { let p=e.parentElement; for (let i=0;i<4&&p&&!lab;i++) { const l=p.querySelector('label'); if (l) lab=l.innerText; p=p.parentElement; } }
 return {label:(lab||'').trim().toLowerCase(), alt:[e.getAttribute('aria-label'),e.name,e.id,e.placeholder].filter(Boolean).join(' ').toLowerCase(),
         type:(e.type||'').toLowerCase(), tag:e.tagName.toLowerCase(), value:e.value||'', required:e.required || e.getAttribute("aria-required")==="true"}; }"""


def _values(job, p, mats: Path | None, settings=None) -> dict:
    v = p.model_dump()
    v["full_name"] = f"{p.first_name} {p.last_name}".strip()
    candidate = resume_parser.ensure_current_profile()
    present = next((role for role in candidate.work_history if role.end_date.lower() == "present"), None)
    v["current_company"] = present.organization if present else ""
    v["current_title"] = present.title if present else ""
    v["current_start"] = present.start_date if present else ""
    v["current_responsibilities"] = "\n".join(present.bullets) if present else ""
    v["school"] = candidate.education[0].institution if candidate.education else ""
    education = candidate.education[0] if candidate.education else None
    v["degree"] = education.degree if education else ""
    v["major"] = education.field if education else ""
    v["graduation_date"] = education.end_date if education else ""
    v["graduation_year"] = v["graduation_date"][-4:] if v["graduation_date"][-4:].isdigit() else ""
    settings = settings or load_settings()
    v["work_authorization"] = settings.work_authorization
    v["start_date"] = settings.earliest_start_date
    v["sponsorship"] = {True: "yes", False: "no", None: ""}[settings.sponsorship_required]
    v["resume_pdf"] = candidate.source_resume if candidate.source_resume.lower().endswith(".pdf") else ""
    v["cover_letter"] = v["cover_letter_pdf"] = v["why_company"] = v["why_role"] = ""
    if mats and (mats / "answers.json").exists():
        answers = json.loads((mats / "answers.json").read_text())
        if answers.get("resume_sha256") == candidate.resume_sha256:
            v["resume_pdf"] = str(next(mats.glob("*_Resume.pdf"), v["resume_pdf"]))
            v["why_role"] = answers.get("why_role", "")
    return v


def _pick(desc: dict, table) -> str | None:
    for text in (desc["label"], desc["alt"]):
        if text:
            for rx, key in table:
                if re.search(rx, text):
                    return key
    return None


def fill(page, v: dict, *, application_form=None) -> list[str]:
    log = []
    scopes = [application_form] if application_form is not None else page.frames
    for frame in scopes:
        for el in frame.locator("input:visible, textarea:visible").all():
            try:
                d = el.evaluate(DESCRIBE)
            except Exception:
                continue
            if d["type"] in ("hidden", "checkbox", "radio", "submit", "button", "file", "search") or d["value"]:
                continue
            key = _pick(d, LONG_FIELDS if d["tag"] == "textarea" else TEXT_FIELDS) or (
                _pick(d, TEXT_FIELDS) if d["tag"] == "textarea" else None)
            if key and v.get(key):
                try:
                    value = v[key]
                    if d["type"] == "month" and key in {"graduation_date", "current_start"}:
                        value = datetime.strptime(value, "%b %Y").strftime("%Y-%m")
                    page.wait_for_timeout(random.randint(35, 100))
                    el.fill(value)
                    log.append(f"filled {key} -> '{(d['label'] or d['alt'])[:50]}'")
                except Exception:
                    log.append(f"Review: could not fill {d['label'] or d['alt']}")
            elif d["required"] or d["tag"] == "textarea":
                log.append(f"Review: {d['label'] or d['alt'] or 'unlabeled question'}")
        for el in frame.locator('select:visible, [role="combobox"]:visible, input[type="checkbox"]:visible, input[type="radio"]:visible').all():
            try:
                d = el.evaluate(DESCRIBE)
                label = d["label"] or d["alt"]
                question = el.evaluate("e => e.closest('fieldset')?.querySelector('legend')?.innerText || ''").lower()
                sponsorship = bool(re.search(r"(?:require|need).{0,25}sponsorship", label + " " + question))
                key = "sponsorship" if sponsorship else _pick(d, TEXT_FIELDS)
                if key and v.get(key):
                    value = str(v[key]).casefold()
                    if d["tag"] == "select":
                        options = el.locator("option").all_text_contents()
                        choice = next((option for option in options if option.strip().casefold() == value), None)
                        if choice is not None:
                            el.select_option(label=choice)
                            log.append(f"filled selection: {key}")
                            continue
                    if el.get_attribute("role") == "combobox":
                        el.click(timeout=1200)
                        choice = frame.get_by_role("option", name=str(v[key]), exact=True)
                        if choice.count() == 1 and choice.is_visible():
                            choice.click(timeout=1200)
                            log.append(f"filled selection: {key}")
                            continue
                        el.press("Escape", timeout=800)
                    if d["type"] == "radio" and sponsorship and label.strip() == value:
                        el.set_checked(True)
                        log.append("filled sponsorship selection")
                        continue
                if label or question:
                    log.append(f"Review selection: {question or label}")
            except Exception:
                log.append("Review: an application selection could not be filled")
        files = frame.locator("input[type=file]").all()
        used_resume = False
        for el in files:
            try:
                d = el.evaluate(DESCRIBE)
                text = d["label"] + " " + d["alt"]
                if re.search(r"cover", text) and v["cover_letter_pdf"]:
                    el.set_input_files(v["cover_letter_pdf"])
                    log.append("uploaded cover letter")
                elif not used_resume and v["resume_pdf"] and re.search(r"\bresume\b|\bcv\b", text):
                    el.set_input_files(v["resume_pdf"])
                    used_resume = True
                    log.append(f"uploaded resume {Path(v['resume_pdf']).name}")
            except Exception:
                log.append("Review: file upload failed")
    return list(dict.fromkeys(log))


CONFIRMATION = re.compile(
    r"^(?:thank you for (?:applying|submitting your application)|"
    r"(?:your )?application (?:was |has been )?(?:successfully )?(?:submitted|received))\b",
    re.I,
)


def _watch_submission(page, job_id, submission):
    """Only synchronize Applied after an observed manual submission and a success message."""
    while not page.is_closed():
        try:
            headers = page.get_by_role("heading").or_(page.get_by_role("alert")).all_inner_texts()
            if submission["seen"] and any(CONFIRMATION.search(header.strip()) for header in headers):
                db.set_status(job_id, "applied")
                tracker.export_applications()
                print("Application confirmation detected. Tracker updated.", flush=True)
                return
            page.wait_for_timeout(900)
        except Exception:
            if page.is_closed():
                return
            try:
                page.wait_for_timeout(900)
            except Exception:
                return


def open_and_fill(job_id: str, check: bool = False) -> list[str]:
    row, p = db.get(job_id), load_profile()
    if row is None or p is None:
        raise SystemExit("Unknown job id or no profile yet.")
    if row["status"] in {"applied", "submission_unconfirmed", "interview", "offer"}:
        raise SystemExit("An application was already sent or may have been sent. Check the tracker.")
    from .tailor_engine import make_materials

    settings = require_application_settings()
    p = p.model_copy(update=settings.application_contact.model_dump())
    mats = Path(make_materials(job_id, p, record=not check))
    v = _values(row, p, mats, settings)
    missing = json.loads(row["missing"] or "[]")
    from playwright.sync_api import sync_playwright  # Deferred: only browser sessions need it.

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(BROWSER_PROFILE), headless=check, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        submission = {"seen": False}
        page.expose_binding("recordJobSubmission", lambda _: submission.update(seen=True))
        page.add_init_script("""(() => {
          document.addEventListener("submit", event => {
            if (event.isTrusted) window.recordJobSubmission();
          }, true);
          document.addEventListener("click", event => {
            if (!event.isTrusted) return;
            const control = event.target.closest?.('button, input[type=submit]');
            const label = (control?.innerText || control?.value || "").trim();
            if (/^(submit(?: application)?|send application)$/i.test(label)) window.recordJobSubmission();
          }, true);
        })()""")
        page.goto(row["apply_url"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(random.randint(900, 1600))
        if not page.locator('input[type="email"]:visible, input[type="file"]').count():
            apply_link = page.get_by_role("link", name=re.compile(r"^(apply|apply now|apply for this job)$", re.I)).first
            if apply_link.is_visible():
                href = apply_link.get_attribute("href")
                target = urljoin(page.url, href or "")
                if href and target != page.url and urlsplit(target).scheme in {"http", "https"}:
                    from .career_watcher import ats_type
                    if urlsplit(page.url).hostname == urlsplit(target).hostname or ats_type(target) != "career_page":
                        page.goto(target, wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(random.randint(900, 1600))
        if page.locator('iframe[src*="captcha"]:visible, [id*="captcha"]:visible').count():
            log = ["Review: CAPTCHA requires manual completion"]
            forms = [
                form for form in page.locator("form:visible").all()
                if form.locator('input[type="email"], input[autocomplete="email"]').count()
                and form.locator('input[type="file"]').count()
            ]
            if len(forms) == 1:
                log.extend(fill(page, v, application_form=forms[0]))
        else:
            log = fill(page, v)
        log.extend(f"Review skill: {skill}" for skill in missing)
        if check:
            shot = resume_parser.DATA_DIR / "last_autofill.png"
            page.screenshot(path=str(shot), full_page=True)
            log.append(f"screenshot: {shot}")
            ctx.close()
            return log
        if not any(message.startswith(("filled", "uploaded")) for message in log):
            log.append("Review: no supported fields were filled. Sign in or open the application form if required.")
        page.evaluate(BANNER)
        if row["status"] in {"new", "materials_ready", "needs_manual_review", "form_opened"}:
            db.set_status(job_id, "form_opened")
        tracker.export_applications()
        for message in log:
            print(message, flush=True)
        if sys.stdin.isatty():
            while not page.is_closed():
                try:
                    action = input("Review the browser form [y/n/edit]: ").strip().lower()
                except EOFError:
                    break
                if action == "n":
                    db.set_status(job_id, "skipped")
                    tracker.export_applications()
                    break
                if action == "edit":
                    print("Edit the form in the browser, then return here.")
                if action == "y":
                    print("Use the browser to submit manually if ready. Close the tab when finished.")
                    if not page.is_closed():
                        _watch_submission(page, job_id, submission)
                    break
        elif not page.is_closed():
            _watch_submission(page, job_id, submission)
        ctx.close()
    return log


def main():
    args = sys.argv[1:]
    log = open_and_fill(args[0], check="--check" in args)
    if "--check" in args:
        print("\n".join(log))


if __name__ == "__main__":
    main()
