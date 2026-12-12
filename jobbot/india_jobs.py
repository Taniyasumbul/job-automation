"""Search Youth4work's public India jobs API using generic role keywords."""
import random
import re
import time
from urllib.parse import urlsplit

import requests

from .sources import Job

API = "https://mcp.youth4work.com/api/v1/public/tools/"
QUERIES = (
    ("engineer", "software"), ("developer", "developer"),
    ("machine learning", "machine learning"), ("ai", "AI"),
    ("data science", "data science"),
)


def _request(endpoint: str, payload: dict) -> dict:
    time.sleep(random.uniform(0.35, 0.7))
    response = requests.post(API + endpoint, json=payload, timeout=(5, 12))
    response.raise_for_status()
    return response.json()


def discover(profile):
    """Yield internship listings while keeping each request bounded."""
    seen = set()
    for keyword, query in QUERIES:
        if not any(keyword in title.lower() for title in profile.target_roles):
            continue
        for page in range(1, 3):
            result = _request("search_jobs", {"query": query, "type": "internship", "page": page})
            for row in result.get("results", []):
                identifier, url = row.get("id"), row.get("url", "")
                if not isinstance(identifier, int) or identifier in seen:
                    continue
                parsed = urlsplit(url)
                if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".youth4work.com"):
                    continue
                if not row.get("title") or not row.get("company"):
                    continue
                seen.add(identifier)
                workplace = ", ".join(filter(None, [row.get("city"), "India"]))
                yield Job(f"y4w:{identifier}", row["company"], row["title"], workplace,
                          "remote" in workplace.lower(), url, url, "", row.get("posted") or "")
            if not result.get("hasMore"):
                break


def read_description(job_id: str) -> str:
    item = _request("get_job", {"job_id": int(job_id.removeprefix("y4w:"))})
    years = re.match(r"\s*(\d+)", str(item.get("experienceYears") or ""))
    experience = f"Requires {years[1]} years of experience" if years else ""
    skills = item.get("skills") or []
    return "\n".join(filter(None, [item.get("summary"), item.get("description"),
                                    experience, ", ".join(skills) if isinstance(skills, list) else skills]))
