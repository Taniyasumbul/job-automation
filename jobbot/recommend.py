"""Rank public job listings for a visitor's temporary, text-based resume."""
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from pypdf import PdfReader

from . import jd_scorer, resume_parser, sources
from .profile import profile_from_candidate
from .locations import infer_country

CATALOG = resume_parser.SHARED_DATA_DIR / "jobs.db"
from .settings import Settings

MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 8
ROLE_SIGNALS = (
    ("Frontend Developer", ("React", "TypeScript", "Vue.js", "Angular", "CSS"), ("frontend", "front-end", "web developer", "ui engineer")),
    ("Backend Developer", ("FastAPI", "Django", "Spring Boot", "Node.js", "Flask", "REST APIs"), ("backend", "back-end", "software engineer", "software developer", "sde")),
    ("Data Analyst", ("Power BI", "Tableau", "Excel", "Pandas", "SQL"), ("data analyst", "business intelligence", "analytics intern")),
    ("Data Engineer", ("Spark", "Airflow", "dbt", "Databricks", "Kafka"), ("data engineer", "data engineering")),
    ("DevOps Engineer", ("Kubernetes", "Terraform", "Jenkins", "GitHub Actions"), ("devops", "platform engineer", "cloud engineer")),
    ("Machine Learning Engineer", ("PyTorch", "TensorFlow", "Scikit-learn", "machine learning"), ("machine learning", "ml engineer", "ml intern")),
    ("QA Engineer", ("Selenium", "Playwright", "Cypress", "test automation"), ("qa engineer", "test engineer", "sdet", "quality assurance")),
    ("Product Manager", ("Product Management", "Product Roadmap", "User Stories"), ("product manager", "product analyst", "product owner")),
    ("UX Designer", ("Figma", "User Research", "Interaction Design", "Wireframing"), ("ux designer", "product designer", "ui designer")),
    ("Marketing Specialist", ("Digital Marketing", "SEO", "Google Analytics", "Google Ads"), ("marketing specialist", "digital marketing", "marketing analyst")),
    ("Financial Analyst", ("Financial Modeling", "Financial Reporting", "Budgeting", "Accounting"), ("financial analyst", "finance analyst", "accountant")),
    ("HR Specialist", ("Recruitment", "Talent Acquisition", "HRIS", "Human Resources"), ("human resources", "talent acquisition", "recruiter", "hr associate")),
    ("Customer Success Specialist", ("Customer Success", "Account Management", "Customer Support"), ("customer success", "customer support", "account manager")),
    ("Accountant", ("Bookkeeping", "GST", "Tally", "Accounts Payable", "Accounts Receivable"), ("accountant", "accounting associate", "accounts payable", "accounts receivable")),
    ("Business Analyst", ("Business Analysis", "Requirements Gathering", "Process Mapping"), ("business analyst", "business systems analyst")),
    ("Graphic Designer", ("Illustrator", "Photoshop", "InDesign", "Graphic Design"), ("graphic designer", "visual designer")),
    ("Mechanical Engineer", ("SolidWorks", "CATIA", "AutoCAD", "Mechanical Engineering"), ("mechanical engineer", "mechanical design", "cad engineer")),
    ("Civil Engineer", ("Civil Engineering", "Revit", "Structural Analysis", "Quantity Surveying"), ("civil engineer", "structural engineer", "quantity surveyor")),
    ("Office Administrator", ("Office Administration", "Office Management", "Administrative Support", "Calendar Management"), ("office administrator", "administrative assistant", "office coordinator")),
    ("Sales Associate", ("Sales Development", "Inside Sales", "Lead Generation", "Salesforce CRM"), ("sales associate", "sales development", "inside sales", "business development")),
    ("Operations Associate", ("Operations Management", "Supply Chain", "Inventory Management", "Logistics"), ("operations associate", "operations analyst", "supply chain", "logistics coordinator")),
    ("Registered Nurse", ("Nursing", "Patient Care", "Registered Nurse"), ("registered nurse", "staff nurse", "clinical nurse")),
    ("Teacher", ("Lesson Planning", "Classroom Management", "Teaching"), ("teacher", "instructor", "educator")),
    ("Software Engineer", ("Python", "Java", "JavaScript", "C++", "C#", "Golang"), ("software engineer", "software engineering", "software developer", "sde", "programmer analyst")),
)


def _job_rows():
    if not CATALOG.is_file():
        return []
    with closing(sqlite3.connect(CATALOG.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
            return []
        return con.execute(
            "SELECT id, company, title, location, remote, url, description, posted "
            "FROM jobs ORDER BY first_seen DESC"
        ).fetchall()


def recommend(content, location="", target_role=""):
    if not content.startswith(b"%PDF-") or len(content) > MAX_BYTES:
        raise ValueError("Choose a PDF resume under 5 MB.")
    with TemporaryDirectory(prefix="jobbot-resume-") as directory:
        source = Path(directory) / "resume.pdf"
        source.write_bytes(content)
        reader = PdfReader(source)
        if reader.is_encrypted or len(reader.pages) > MAX_PAGES:
            raise ValueError("Use an unlocked PDF of eight pages or fewer.")
        candidate = resume_parser.build_profile(source, persist=False)
    if len(candidate.resume_text.split()) < 15:
        raise ValueError("This PDF has too little readable text. Try a text-based PDF export.")
    country = infer_country(location) or location
    settings = Settings(preferred_locations=[country] if country else [], open_to_remote=True)
    profile = profile_from_candidate(candidate, settings)
    resume = candidate.resume_text
    for title, signals, keywords in ROLE_SIGNALS:
        evidence = [term for term in signals if jd_scorer.mentions(resume, term)]
        has_role_title = any(jd_scorer.mentions(resume, term) for term in (title, *keywords))
        if not evidence and not has_role_title:
            continue
        profile.target_roles.append(title)
        profile.title_keywords.extend(keywords)
        profile.top_skills.extend(evidence)
    reported_years = re.search(r"\b(\d{1,2})\+?\s+years?\s+of\s+(?:professional\s+|relevant\s+)?experience\b", resume, re.I)
    if reported_years:
        profile.years_experience = max(profile.years_experience, int(reported_years[1]))
        if profile.years_experience >= 6:
            profile.seniority = "senior"
        elif profile.years_experience >= 3:
            profile.seniority = "mid"
        elif profile.years_experience >= 1:
            profile.seniority = "junior"
    if target_role:
        profile.target_roles.insert(0, target_role)
        exact_keywords = next((keywords for title, _, keywords in ROLE_SIGNALS
                               if target_role.casefold() in {title.casefold(), *keywords}), ())
        profile.title_keywords = [target_role, *exact_keywords]
    profile.title_keywords = list(dict.fromkeys(profile.title_keywords))
    profile.top_skills = list(dict.fromkeys(profile.top_skills))
    rows = _job_rows()
    locations = [(row["location"] or "", bool(row["remote"])) for row in rows]
    location_allowed = {location: not profile.search_area.locations or profile.search_area.accepts(*location)
                        for location in set(locations)}
    location_count = sum(location_allowed[location] for location in locations)
    identity = {"candidateName": candidate.contact.name[:120], "graduation": profile.graduation,
                "catalogSize": len(rows), "catalogLocationCount": location_count}
    matches, related = [], []
    if not profile.title_keywords:
        return {**identity, "roles": [], "skills": profile.top_skills[:24], "locations": profile.search_area.locations,
                "jobs": [], "count": 0, "related": [], "relatedCount": 0}
    seen_urls = set()
    for row, location in zip(rows, locations):
        if not location_allowed[location]:
            continue
        url = row["url"] or ""
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or url in seen_urls:
            continue
        job = sources.Job(row["id"], row["company"], row["title"], row["location"] or "",
                          bool(row["remote"]), url, url, row["description"] or "", row["posted"])
        if not any(jd_scorer.mentions(job.title, term) for term in profile.title_keywords):
            continue
        if jd_scorer.is_seniority_mismatch(job.title, profile):
            continue
        fit = jd_scorer.assess(job.title, job.description, profile, settings=settings) if job.description.strip() else None
        if fit and fit.hard_mismatch:
            continue
        seen_urls.add(url)
        item = {"title": job.title, "company": job.company, "location": job.location,
                "url": job.url, "matched": fit.matched[:8] if fit else []}
        if fit and fit.score >= settings.match_threshold:
            matches.append({**item, "score": fit.score})
        else:
            related.append({**item, "reason": "Limited skill overlap" if fit else "Job description unavailable"})
    matches.sort(key=lambda job: job["score"], reverse=True)
    related.sort(key=lambda job: len(job["matched"]), reverse=True)
    return {**identity, "roles": list(dict.fromkeys(profile.target_roles)), "skills": profile.top_skills[:24],
            "locations": profile.search_area.locations if profile.search_area else [],
            "jobs": matches[:20], "count": len(matches), "related": related[:12], "relatedCount": len(related)}



if __name__ == "__main__":
    try:
        options = [arg.strip()[:90] for arg in sys.argv[1:3]]
        print(json.dumps(recommend(sys.stdin.buffer.read(MAX_BYTES + 1), *options)))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
    except OSError:
        print(json.dumps({"error": "Use an unlocked, text-based PDF resume under 5 MB and eight pages."}))
    except Exception:
        print(json.dumps({"error": "Could not analyze this PDF or read the job catalog."}))
