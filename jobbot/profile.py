"""Read any resume PDF and turn it into a search profile (target roles, keywords, locations...)."""
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import llm, resume_parser
from .settings import load_settings, save_settings
from .locations import SearchArea, resolve_area

DATA = resume_parser.DATA_DIR
RESUME_PATH = DATA / "resume.pdf"


class Profile(BaseModel):
    first_name: str
    last_name: str
    email: str
    phone: str
    current_location: str
    linkedin: str
    github: str
    portfolio: str
    seniority: Literal["intern_or_new_grad", "junior", "mid", "senior"]
    years_experience: float
    graduation: str
    job_types: list[str]               # e.g. ["internship", "full-time new grad"]
    target_roles: list[str]            # human-readable role names
    title_keywords: list[str]          # lowercase words/phrases a matching job title should contain
    exclude_title_keywords: list[str]  # lowercase words that disqualify a title (e.g. "senior", "sales")
    preferred_locations: list[str]
    search_area: SearchArea | None = None
    open_to_remote: bool
    top_skills: list[str]
    summary: str                       # 3-4 sentence candidate summary used for fit scoring
    resume_text: str                   # full plain text of the resume


def build_profile(resume_pdf) -> Profile | None:
    DATA.mkdir(exist_ok=True)
    source = Path(resume_pdf).resolve()
    if source != RESUME_PATH.resolve():
        shutil.copyfile(source, RESUME_PATH)
    return load_profile()


def save_profile(profile: Profile, remote_preference: bool | None = None):
    """Persist geographic preferences separately from resume evidence."""
    settings = load_settings()
    settings.preferred_locations = profile.preferred_locations
    settings.open_to_remote = remote_preference
    save_settings(settings)


def load_profile() -> Profile | None:
    try:
        candidate = resume_parser.ensure_current_profile()
    except FileNotFoundError:
        return None
    return profile_from_candidate(candidate, load_settings())


def profile_from_candidate(candidate, settings) -> Profile:
    area = resolve_area(candidate, settings)
    first, _, last = candidate.contact.name.partition(" ")
    tier = {
        "Intern": "intern_or_new_grad", "New Grad": "intern_or_new_grad",
        "Junior": "junior", "Mid-Level": "mid", "Senior": "senior",
    }[candidate.experience_tier]
    return Profile(
        first_name=first, last_name=last, email=candidate.contact.email,
        phone=candidate.contact.phone, current_location=candidate.contact.location,
        linkedin=candidate.contact.linkedin, github=candidate.contact.github,
        portfolio=candidate.contact.portfolio, seniority=tier,
        years_experience=candidate.years_experience, graduation=candidate.graduation_timeline,
        job_types=["internship", "new grad"] if tier == "intern_or_new_grad" else ["full-time"],
        target_roles=candidate.target_role_titles, title_keywords=candidate.matching_keywords,
        exclude_title_keywords=candidate.exclude_title_keywords,
        preferred_locations=settings.preferred_locations, search_area=area,
        open_to_remote=area.remote,
        top_skills=list(dict.fromkeys(candidate.core_languages + candidate.frameworks_tools +
                                      [skill for project in candidate.projects for skill in project.tech_stack])),
        summary=candidate.summary, resume_text=candidate.resume_text,
    )
