"""Per-job application materials: tailored resume (PDF), cover letter (PDF + text), short answers."""
import hashlib
from io import BytesIO

from pypdf import PdfReader
import html
import json
import re

from pydantic import BaseModel

from . import db, jd_scorer, llm, resume_parser, tracker
from .profile import Profile

APPS = resume_parser.DATA_DIR / "applications"


class Entry(BaseModel):
    heading: str        # e.g. "AI Research Intern — Lightning Leap Analytics"
    meta: str           # e.g. "Jan 2026 – Present · Remote"
    bullets: list[str]


class SkillGroup(BaseModel):
    label: str
    items: list[str]


class Materials(BaseModel):
    headline: str
    summary: str
    skills: list[SkillGroup]
    experience: list[Entry]
    projects: list[Entry]
    education: list[Entry]
    achievements: list[str]
    cover_letter: str           # plain text, 200-300 words, no address block
    why_company: str            # 60-100 words
    why_role: str               # 60-100 words
    changes_made: list[str]     # what was reordered/reworded for this job
    gaps_to_address: list[str]  # honest gaps vs. the job, for the candidate to think about


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:60]


def _contact_line(p: Profile) -> str:
    parts = [p.phone, p.email, p.current_location, p.linkedin, p.github, p.portfolio]
    return " · ".join(html.escape(x) for x in parts if x)


CSS = """
@page { size: Letter; margin: 10mm 12mm; }
body { font-family: "Latin Modern Roman", "Times New Roman", serif; font-size: 10pt; color: #111; line-height: 1.16; }
h1 { font-size: 16pt; margin: 0; text-align: center; }
.contact { text-align: center; font-size: 8.5pt; margin: 2px 0 6px; overflow-wrap: anywhere; }
h2 { font-size: 10.5pt; font-variant: small-caps; border-bottom: 1px solid #555; margin: 7px 0 3px; }
.entry { margin: 0 0 3px; }
.row { display: flex; justify-content: space-between; gap: 9px; }
.row b { font-weight: 700; }
.meta { white-space: nowrap; font-size: 9pt; }
ul { margin: 1px 0 0 14px; padding: 0; }
li, p { margin: 1px 0; }
"""


def render_resume_html(p: Profile, m: Materials) -> str:
    e = html.escape

    def entries(xs):
        return "".join(
            f'<div class="entry"><div class="row"><b>{e(x.heading)}</b><span class="meta">{e(x.meta)}</span></div>'
            + ("<ul>" + "".join(f"<li>{e(b)}</li>" for b in x.bullets) + "</ul>" if x.bullets else "") + "</div>"
            for x in xs)

    skills = "".join(f"<p><b>{e(g.label)}:</b> {e(', '.join(g.items))}</p>" for g in m.skills)
    ach = "<ul>" + "".join(f"<li>{e(a)}</li>" for a in m.achievements) + "</ul>" if m.achievements else ""
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<h1>{e(p.first_name)} {e(p.last_name)}</h1><div class="contact">{_contact_line(p)}</div>
<h2>Education</h2>{entries(m.education)}
{"<h2>Experience</h2>" + entries(m.experience) if m.experience else ""}
<h2>Projects</h2>{entries(m.projects)}
<h2>Technical Skills</h2>{skills}
{"<h2>Achievements</h2>" + ach if ach else ""}
</body></html>"""


def _render_single_page(profile, materials, destination):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        for scale in (1, 0.96, 0.92, 0.88):
            document = render_resume_html(profile, materials)
            page.set_content(document, wait_until="load")
            pdf = page.pdf(scale=scale, print_background=True, prefer_css_page_size=True)
            if len(PdfReader(BytesIO(pdf)).pages) == 1:
                destination.write_bytes(pdf)
                return document

        # Keep the most relevant evidence intact when a larger resume must be shortened.
        materials.achievements = materials.achievements[:2]
        for entry in materials.projects:
            entry.bullets = entry.bullets[:2]
        for entry in materials.experience:
            entry.bullets = entry.bullets[:3]
        document = render_resume_html(profile, materials)
        page.set_content(document, wait_until="load")
        pdf = page.pdf(scale=0.88, print_background=True, prefer_css_page_size=True)
        if len(PdfReader(BytesIO(pdf)).pages) != 1:
            raise ValueError("A readable one-page PDF could not be rendered from this resume.")
        destination.write_bytes(pdf)
        return document


def make_materials(job_id: str, p: Profile, *, record: bool = True) -> str:
    row = db.get(job_id)
    if row is None:
        raise KeyError(job_id)
    from .pipeline import matches
    from .settings import load_settings
    from .sources import Job

    candidate = resume_parser.ensure_current_profile()
    job = Job(row["id"], row["company"], row["title"], row["location"], bool(row["remote"]),
              row["url"], row["apply_url"], row["description"], row["posted"])
    allowed, reason = matches(job, p)
    fit = jd_scorer.assess(row["title"], row["description"], p)
    if not allowed or fit.hard_mismatch or fit.score < load_settings().match_threshold:
        raise ValueError(f"Job is outside the eligible match set: {reason or fit.reason}")

    def relevance(text):
        return sum(jd_scorer.mentions(text, term) for term in fit.matched)

    def order(items):
        return sorted(items, key=relevance, reverse=True)

    experience = [
        Entry(heading=f"{entry.title} · {entry.organization}",
              meta=f"{entry.start_date} – {entry.end_date}", bullets=order(entry.bullets))
        for entry in candidate.work_history
    ]
    projects = [
        Entry(heading=entry.name, meta=entry.dates,
              bullets=order(entry.bullets) + [", ".join(entry.tech_stack)])
        for entry in candidate.projects
    ]
    projects.sort(key=lambda entry: relevance(" ".join(entry.bullets)), reverse=True)
    evidence = projects[0] if projects else (experience[0] if experience else None)
    answer = f"{evidence.heading}: {evidence.bullets[0]}" if evidence and evidence.bullets else ""
    m = Materials(
        headline="", summary="",
        skills=[SkillGroup(label="Languages", items=order(candidate.core_languages)),
                SkillGroup(label="Tools and domains", items=order(candidate.frameworks_tools))],
        experience=experience, projects=projects,
        education=[Entry(heading=f"{entry.institution} · {entry.degree} {entry.field}".strip(),
                         meta=entry.end_date, bullets=[entry.cgpa] if entry.cgpa else [])
                   for entry in candidate.education],
        achievements=candidate.achievements + candidate.activities,
        cover_letter="", why_company="", why_role=answer,
        changes_made=["Ordered project and bullet evidence by recognized JD skills."],
        gaps_to_address=fit.missing,
    )
    suffix = hashlib.sha256(job_id.encode()).hexdigest()[:10]
    out = APPS / f"{_slug(row['company'] + '_' + row['title'])}_{suffix}"
    out.mkdir(parents=True, exist_ok=True)
    name = _slug(f"{p.first_name}_{p.last_name}")
    document = _render_single_page(p, m, out / f"{name}_Resume.pdf")
    (out / "resume.html").write_text(document)
    (out / "answers.json").write_text(json.dumps({"why_role": m.why_role, "resume_sha256": candidate.resume_sha256}, indent=2))
    (out / "notes.md").write_text(
        f"# {row['title']} at {row['company']}\n\nJob page: {row['url']}\nApply: {row['apply_url']}\n\n"
        f"## Why this company\n{m.why_company}\n\n## Why this role\n{m.why_role}\n\n"
        "## What was changed in the resume\n" + "\n".join(f"- {x}" for x in m.changes_made) +
        "\n\n## Gaps to be ready to talk about\n" + "\n".join(f"- {x}" for x in m.gaps_to_address) + "\n")
    if record:
        db.set_materials(job_id, str(out))
        tracker.export_applications()
    return str(out)
