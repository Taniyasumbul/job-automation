"""Resume-first candidate profile extraction and automatic refresh support."""

from __future__ import annotations

import hashlib
import re
import tempfile
import os
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

ROOT = Path(__file__).resolve().parent.parent
SHARED_DATA_DIR = ROOT / "data"
DATA_DIR = Path(os.environ.get("JOBBOT_WORKSPACE_DIR", SHARED_DATA_DIR))
DEFAULT_RESUME = DATA_DIR / "resume.pdf"
PROFILE_PATH = DATA_DIR / "candidate_profile.json"


class Contact(BaseModel):
    name: str
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""


class Education(BaseModel):
    institution: str
    degree: str
    field: str = ""
    location: str = ""
    start_date: str = ""
    end_date: str = ""
    cgpa: str = ""


class Experience(BaseModel):
    title: str
    organization: str
    location: str = ""
    start_date: str = ""
    end_date: str = ""
    bullets: list[str] = Field(default_factory=list)


class Project(BaseModel):
    name: str
    tech_stack: list[str] = Field(default_factory=list)
    dates: str = ""
    bullets: list[str] = Field(default_factory=list)


class CandidateProfile(BaseModel):
    source_resume: str
    resume_sha256: str
    generated_date: str
    schema_version: Literal[6]
    contact: Contact
    core_languages: list[str] = Field(default_factory=list)
    frameworks_tools: list[str] = Field(default_factory=list)
    domain_areas: list[str] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    graduation_timeline: str
    experience_tier: Literal["Intern", "New Grad", "Junior", "Mid-Level", "Senior"]
    years_experience: float
    work_history: list[Experience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    activities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    target_role_titles: list[str] = Field(default_factory=list)
    matching_keywords: list[str] = Field(default_factory=list)
    exclude_title_keywords: list[str] = Field(default_factory=list)
    preferred_locations: list[str] = Field(default_factory=list)
    open_to_remote: bool = True
    summary: str
    resume_text: str


def extract_pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("PDF parsing requires pypdf. Install it with: pip install pypdf") from exc
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def locate_resume() -> Path:
    candidates = [DEFAULT_RESUME]
    candidates += sorted(DATA_DIR.glob("resume.*"))
    candidates += sorted(DATA_DIR.glob("*.docx"))
    if DATA_DIR == SHARED_DATA_DIR:
        candidates += sorted(ROOT.glob("resume.*")) + sorted(ROOT.glob("*.docx"))
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix.lower() in {".pdf", ".tex", ".docx"}:
            return candidate
    raise FileNotFoundError("No resume.pdf, resume.tex, or .docx found in data/ or the project root")


def _section(text: str, name: str) -> str:
    names = ["Education", "Technical Skills", "Experience", "Co-Curricular Activities",
             "Projects", "Achievements & Certifications", "Leadership & Achievements"]
    heading = r"(?im)^[ \t]*(" + "|".join(map(re.escape, names)) + r")[ \t]*$"
    sections = list(re.finditer(heading, text))
    for index, section in enumerate(sections):
        if section.group(1).casefold() == name.casefold():
            end = sections[index + 1].start() if index + 1 < len(sections) else len(text)
            return text[section.end():end].strip()
    return ""


def _extract_email(text: str) -> str:
    match = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", text)
    return match.group(0) if match else ""


def _extract_phone(text: str) -> str:
    match = re.search(r"(?:\+\d{1,3}[- ]?)?(?:\(?\d{2,4}\)?[- ]?)\d{6,12}", text)
    return match.group(0) if match else ""


def _extract_link(text: str, marker: str) -> str:
    match = re.search(rf"(?:https?://)?(?:www\.)?{re.escape(marker)}[^\s|]+", text, re.I)
    return match.group(0).rstrip(".,") if match else ""


def _bullets(text: str) -> list[str]:
    parts = re.split(r"(?m)^\s*[-–•\x88]\s+", text)
    return [" ".join(part.split()) for part in parts[1:] if part.strip()]


def build_profile(resume_path: Path | None = None, *, persist: bool = True) -> CandidateProfile:
    resume_path = (resume_path or locate_resume()).resolve()
    suffix = resume_path.suffix.lower()
    if suffix == ".pdf":
        text = extract_pdf_text(resume_path)
    elif suffix == ".tex":
        text = resume_path.read_text(encoding="utf-8")
    else:
        from xml.etree import ElementTree
        from zipfile import ZipFile

        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        with ZipFile(resume_path) as document:
            root = ElementTree.fromstring(document.read("word/document.xml"))
        text = "\n".join("".join(node.text or "" for node in paragraph.findall(".//w:t", ns))
                         for paragraph in root.findall(".//w:p", ns))


    text = re.sub(r"\n\s*\n", "\n", text).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    name = lines[0] if lines else ""

    education_section = _section(text, "Education")
    education: list[Education] = []
    for institution_line, credential_line in zip(
        education_section.splitlines()[::2], education_section.splitlines()[1::2]
    ):
        dates = r"\s+((?:[A-Z][a-z]{2} )?\d{4})(?:\s*[–-]\s*((?:[A-Z][a-z]{2} )?\d{4}))?$"
        date_match = re.search(dates, institution_line) or re.search(dates, credential_line)
        if not date_match:
            continue
        start, end = date_match.groups()
        institution = re.sub(dates, "", institution_line)
        credential = re.sub(dates, "", credential_line)
        location_match = re.search(r"(?:,\s*|\s+)(Delhi[-– ]NCR)$", institution, re.I)
        if location_match:
            name_part = institution[:location_match.start()]
            location = location_match.group(1)
        else:
            name_part, _, location = institution.partition(", ")
        degree = re.split(r";?\s+CGPA:\s*", credential, maxsplit=1)[0]
        score = ""
        cgpa = re.search(r"CGPA:\s*([\d.]+/[\d.]+)", credential)
        if cgpa:
            score = cgpa.group(1)
        degree, _, field = degree.partition(" in ")
        education.append(Education(institution=name_part, location=location, degree=degree,
                                   field=field, start_date=start if end else "",
                                   end_date=end or start, cgpa=score))
    graduation = next((entry.end_date for entry in education if entry.degree.startswith(("B.", "M."))), "")
    today = date.today()
    graduation_month = datetime.strptime(graduation, "%b %Y").date() if re.fullmatch(r"[A-Z][a-z]{2} \d{4}", graduation) else None

    skill_section = _section(text, "Technical Skills")
    label_values: dict[str, list[str]] = {}
    for line in skill_section.splitlines():
        if ":" in line:
            label, values = line.split(":", 1)
            label_values[label.strip().lower()] = [v.strip() for v in values.split(",") if v.strip()]
    languages = label_values.get("languages", [])
    frameworks_tools = sorted({
        skill for label, values in label_values.items() if label != "languages" for skill in values
    }, key=str.lower)


    work_history: list[Experience] = []
    exp_section = _section(text, "Experience")
    activity_section = _section(text, "Co-Curricular Activities")
    experience_text = exp_section
    entries = re.split(r"(?=^[A-Za-z][^\n]*?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}\s*[–-])", experience_text, flags=re.M)
    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue
        header_match = re.match(r"(?P<title>.+?)\s+(?P<dates>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}\s*[–-]\s*(?:Present|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)?\s*\d{0,4})", entry, re.I)
        if not header_match:
            continue
        remainder = entry[header_match.end():].strip()
        organization_line, *bullet_lines = [l.strip() for l in remainder.splitlines() if l.strip()]
        bullets = _bullets("\n".join(bullet_lines))
        dates = header_match.group("dates")
        work_history.append(Experience(
            title=header_match.group("title").strip(),
            organization=organization_line,
            start_date=dates.split("–")[0].split("-")[0].strip() if "–" in dates or "-" in dates else "",
            end_date=re.split(r"[–-]", dates)[-1].strip() if re.search(r"[–-]", dates) else "",
            bullets=bullets,
        ))

    months = set()
    for entry in work_history:
        try:
            start = datetime.strptime(entry.start_date, "%b %Y").date()
            end = today if entry.end_date.lower() == "present" else datetime.strptime(entry.end_date, "%b %Y").date()
        except ValueError:
            continue
        months.update(range(start.year * 12 + start.month, end.year * 12 + end.month))
    years = len(months) / 12
    if graduation_month and (graduation_month.year, graduation_month.month) >= (today.year, today.month):
        tier = "Intern"
    elif years < 1:
        tier = "New Grad"
    elif years < 3:
        tier = "Junior"
    elif years < 6:
        tier = "Mid-Level"
    else:
        tier = "Senior"
    # Internship and unspecified roles do not establish full-time experience.
    if tier == "Junior" and graduation_month and today.year - graduation_month.year <= 1:
        tier = "New Grad"

    projects: list[Project] = []
    project_section = _section(text, "Projects")
    project_headers = re.findall(r"(?m)^([^\n]+)\|([^\n]+)\b(?:2024|2025|2026|Present)?", project_section)
    if project_headers:
        chunks = re.split(r"(?=^[^\n]+\|[^\n]+)", project_section, flags=re.M)
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            header = re.match(r"(?P<name>[^|]+)\|(?P<stack>[^\n]+)", chunk)
            if not header:
                continue
            first_line = header.group(0)
            date_match = re.search(r"(Nov|Dec|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct)\s+202[0-9](?:\s*[–-]\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)?\s*202[0-9])?|202[0-9].*Present|202[0-9]", first_line)
            bullets = _bullets("\n".join(chunk.splitlines()[1:]))
            stack = header.group("stack")
            if date_match:
                stack = first_line[header.start("stack"):date_match.start()].rstrip()
            projects.append(Project(
                name=header.group("name").strip(),
                tech_stack=[x.strip() for x in stack.split(",") if x.strip()],
                dates=date_match.group(0).strip() if date_match else "",
                bullets=bullets,
            ))

    achievements_section = _section(text, "Achievements & Certifications") or _section(text, "Leadership & Achievements")
    achievements = _bullets(achievements_section)

    domain_areas = sorted({x for x in ["Artificial Intelligence", "Machine Learning", "Generative AI", "LLM Agents", "RAG", "Computer Vision", "Backend Development", "Full-Stack Development", "IoT"] if x.lower() in text.lower()}, key=str.lower)
    role_evidence = [
        ("AI Developer", ["ai developer"], ["ai developer", "applied ai engineer", "ai engineer", "ai intern", "research engineering intern"]),
        ("AI Research Intern", ["ai research"], ["ai research intern", "ai research"]),
        ("Generative AI Engineer", ["langgraph", "rag"], ["generative ai", "gen ai", "genai", "llm engineer"]),
        ("Machine Learning Engineer", ["pytorch", "tensorflow"], ["machine learning", "ml engineer", "ml intern", "ai/ml"]),
        ("Data Science Intern", ["pandas", "scikit-learn"], ["data science intern", "data scientist intern", "data science trainee", "data scientist"]),
        ("Computer Vision Engineer", ["object detection", "opencv"], ["computer vision"]),
        ("Full-Stack Software Engineer", ["next.js", "postgresql"], [
            "full stack", "full-stack", "software engineer", "software engineering", "software developer",
            "software development engineer", "sde", "systems engineer", "system engineer",
            "programmer analyst", "graduate engineer trainee", "graduate software engineer",
            "backend intern", "frontend intern", "front-end intern", "back-end intern",
            "backend developer", "frontend developer", "back-end developer", "front-end developer",
            "backend engineer", "back-end engineer", "frontend engineer", "front-end engineer",
            "application developer", "associate engineer", "engineering trainee", "get",
        ]),
    ]
    supported_roles = [
        (title, keywords)
        for title, evidence, keywords in role_evidence
        if all(term in text.casefold() for term in evidence)
    ]
    target_roles = [title for title, _ in supported_roles]
    matching_keywords = [keyword for _, keywords in supported_roles for keyword in keywords]

    profile = CandidateProfile(
        source_resume=str(resume_path),
        resume_sha256=hashlib.sha256(resume_path.read_bytes()).hexdigest(),
        generated_date=today.isoformat(),
        schema_version=6,
        contact=Contact(
            name=name,
            email=_extract_email(text),
            phone=_extract_phone(text),
            location="",
            linkedin=_extract_link(text, "linkedin.com/in/"),
            github=_extract_link(text, "github.com/"),
        ),
        core_languages=languages,
        frameworks_tools=frameworks_tools,
        domain_areas=domain_areas,
        education=education,
        graduation_timeline=graduation,
        experience_tier=tier,
        years_experience=years,
        work_history=work_history,
        projects=projects,
        activities=[" ".join(line.split()) for line in re.split(r"\n(?=– )", activity_section) if line.strip()],
        achievements=achievements,
        target_role_titles=target_roles,
        matching_keywords=matching_keywords,
        exclude_title_keywords=["senior", "staff", "principal", "lead", "manager", "director", "head", "architect", "vp", "sales", "recruiter", "marketing", "support", "solutions engineer"],
        preferred_locations=[],
        open_to_remote=False,
        summary=", ".join(target_roles),
        resume_text=text,
    )
    if persist:
        save_profile(profile)
    return profile


def save_profile(profile: CandidateProfile) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA_DIR, delete=False) as output:
        tmp = Path(output.name)
        output.write(profile.model_dump_json(indent=2) + "\n")
    tmp.replace(PROFILE_PATH)
    return PROFILE_PATH


def load_profile() -> CandidateProfile | None:
    if not PROFILE_PATH.exists():
        return None
    return CandidateProfile.model_validate_json(PROFILE_PATH.read_text())


def profile_is_current(resume_path: Path | None = None) -> bool:
    try:
        profile = load_profile()
    except ValidationError:
        return False
    if not profile:
        return False
    resume_path = (resume_path or locate_resume()).resolve()
    digest = hashlib.sha256(resume_path.read_bytes()).hexdigest()
    return profile.resume_sha256 == digest and profile.source_resume == str(resume_path) and profile.generated_date == date.today().isoformat()


def ensure_current_profile(resume_path: Path | None = None) -> CandidateProfile:
    if not profile_is_current(resume_path):
        return build_profile(resume_path)
    profile = load_profile()
    assert profile is not None
    return profile


if __name__ == "__main__":
    p = build_profile()
    print(p.model_dump_json(indent=2))
