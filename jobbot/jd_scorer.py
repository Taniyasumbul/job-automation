"""Score resume evidence and identify hard eligibility conflicts."""
import re
from dataclasses import dataclass

from .settings import load_settings


SENIOR_TITLE = re.compile(r"\b(?:senior|sr|snr|staff|lead|principal|manager|director)\b", re.I)
SENIOR_TECH_LEVEL = re.compile(r"\b(?:sde|engineer|developer)\s*[-–]?\s*(?:iii|iv|v|[3-9])\b", re.I)
EARLY_CAREER = re.compile(
    r"\b(?:intern(?:ship)?|new[- ]?grad(?:uate)?|early[- ]career|entry[- ]level|fresher|junior|graduate trainee|university graduate|graduate engineer)\b",
    re.I,
)


@dataclass
class Assessment:
    score: int
    reason: str
    matched: list[str]
    missing: list[str]
    hard_mismatch: bool = False


def mentions(text: str, term: str) -> bool:
    return bool(re.search(r"(?<![\w])" + re.escape(term) + r"(?![\w])", text, re.I))


def is_seniority_mismatch(title, profile):
    if profile.seniority not in {"intern_or_new_grad", "junior"}:
        return False
    return bool(SENIOR_TITLE.search(title) or SENIOR_TECH_LEVEL.search(title))


def assess(title: str, description: str, profile, *, settings=None) -> Assessment:
    if is_seniority_mismatch(title, profile):
        return Assessment(0, "Senior, lead, or management title", [], [], True)
    if not description.strip():
        return Assessment(0, "Job description unavailable", [], [], True)
    settings = settings if settings is not None else load_settings()
    flags = []
    if settings.sponsorship_required and re.search(
        r"no (?:visa )?sponsorship|sponsorship (?:is )?not (?:available|provided|offered)", description, re.I,
    ):
        flags.append("Employer states sponsorship is unavailable")
    clauses = re.split(r"[\n;]+|(?<=[.!?,])\s+(?=[A-Z])", description)
    requirements = [
        clause for clause in clauses
        if not re.search(r"preferred|nice.to.have|a plus|bonus|added advantage|desirable", clause, re.I)
    ]
    if re.search(r"\b(?:completed|hold)\s+(?:a\s+)?(?:Ph\.?D\.?|master.s degree)|\b(?:Ph\.?D\.?|master.s degree)\s+(?:is )?required", description, re.I):
        flags.append("Required graduate credential needs review")
    grad = re.search(r"\b20\d{2}\b", profile.graduation)
    graduation_requirements = re.findall(
        r"\b(?:class of|graduating in|graduation year(?: of)?|batch of)\s+(20\d{2})(?=[.\n,;]|$)",
        "\n".join(requirements), re.I,
    )
    if grad and graduation_requirements and grad[0] not in graduation_requirements:
        flags.append("Stated graduation year differs from the resume")
    years = []
    quantity = r"(\d{1,2})\s*(?:(?:[-–—]|to)\s*\d{1,2})?\s*\+?[- ]*years?"
    for clause in requirements:
        if re.search(r"years? (?:of|in) (?:study|college|school|university|education|enrollment|internship)", clause, re.I):
            continue
        for pattern in (
            r"\b" + quantity + r"\s+(?:in|of|as|working|experience)\b",
            r"\b(?:experience|yoe)\s*[:=]\s*" + quantity,
            r"\b" + quantity + r"\b(?=[^.!?]{0,150}\bexperience\b)",
        ):
            years.extend(int(value) for value in re.findall(pattern, clause, re.I))
    minimum_years = max(years, default=0)
    if minimum_years >= 2 and profile.seniority == "intern_or_new_grad":
        return Assessment(0, f"Requires {minimum_years} years of experience", [], [], True)
    if minimum_years >= 2 and minimum_years > profile.years_experience:
        return Assessment(0, f"Requires {minimum_years} years of experience", [], [], True)
    vocabulary = set(profile.top_skills) | {
        "Golang", "Rust", "Ruby", "Scala", "Spark", "GCP", "Azure", "C#", "Django",
        "FastAPI", "Kafka", "Redis", "Terraform", "Spring Boot", "Swift", "Kotlin",
        "Software Development", "REST APIs", "Data Structures", "Algorithms",
    }
    required = [term for term in sorted(vocabulary, key=str.casefold)
                if mentions("\n".join(requirements), term)]
    evidence = {term.casefold() for term in profile.top_skills}
    matched = [term for term in required if term.casefold() in evidence]
    missing = [term for term in required if term.casefold() not in evidence] + flags
    if not required:
        return Assessment(0, "No supported technical requirements identified", [], [])
    relevance = any(mentions(title, keyword) for keyword in profile.title_keywords)
    score = round(80 * len(matched) / len(required)) + (20 if relevance else 0)
    reason = f"{len(matched)}/{len(required)} recognized technical terms supported"
    if missing:
        reason += "; missing evidence: " + ", ".join(missing)
    return Assessment(score, reason, matched, missing)
