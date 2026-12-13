"""Fetch open jobs from public ATS job feeds (Greenhouse, Lever, Ashby)."""
import concurrent.futures as cf
import html
import json
from datetime import datetime, timedelta
import re
from pathlib import Path
from dataclasses import dataclass

import requests
import yaml

from .llm import ROOT

COMPANIES_PATH = ROOT / "companies.yaml"
COMPANIES_JSON_PATH = ROOT / "data" / "companies.json"
BOARD_CATALOG = Path(__file__).with_name("india_boards.json")
HEADERS = {"User-Agent": "job-finder/1.0"}


@dataclass
class Job:
    id: str
    company: str
    title: str
    location: str
    remote: bool
    url: str
    apply_url: str
    description: str
    posted: str
    work_mode: str = ""


def html_to_text(h: str) -> str:
    h = html.unescape(h or "")
    h = re.sub(r"<li[^>]*>", "\n- ", h)
    h = re.sub(r"<(br|/p|/div|/li|/h\d)[^>]*>", "\n", h)
    h = re.sub(r"<[^>]+>", "", h)
    h = html.unescape(h)
    return re.sub(r"\n\s*\n+", "\n\n", h).strip()


def _greenhouse(c, *, include_content=False):
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{c['slug']}/jobs",
                     params={"content": str(include_content).lower()}, headers=HEADERS, timeout=40)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        url = j.get("absolute_url", "")
        apply = url if "greenhouse.io" in url else f"https://job-boards.greenhouse.io/{c['slug']}/jobs/{j['id']}"
        yield Job(f"gh:{c['slug']}:{j['id']}", c["name"], j["title"], loc, "remote" in loc.lower(),
                  url, apply, html_to_text(j.get("content", "")), j.get("first_published") or j.get("updated_at") or "")


def greenhouse_description(job_id: str) -> str:
    _, slug, identifier = job_id.split(":")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", slug) or not identifier.isdecimal():
        raise ValueError("Invalid Greenhouse job identifier")
    response = requests.get(
        f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{identifier}",
        headers=HEADERS, timeout=(5, 12),
    )
    response.raise_for_status()
    return html_to_text(response.json().get("content", ""))


def _lever(c):
    r = requests.get(f"https://api.lever.co/v0/postings/{c['slug']}?mode=json", headers=HEADERS, timeout=40)
    r.raise_for_status()
    for j in r.json():
        cat = j.get("categories") or {}
        locs = cat.get("allLocations") or [cat.get("location", "")]
        desc = j.get("descriptionPlain", "") + "\n\n" + "\n\n".join(
            f"{x.get('text', '')}\n{html_to_text(x.get('content', ''))}" for x in j.get("lists", [])
        ) + "\n\n" + (j.get("additionalPlain") or "")
        yield Job(f"lv:{c['slug']}:{j['id']}", c["name"], j["text"], ", ".join(filter(None, locs)),
                  j.get("workplaceType") == "remote", j["hostedUrl"], j.get("applyUrl") or j["hostedUrl"] + "/apply",
                  desc.strip(), str(j.get("createdAt", "")), j.get("workplaceType") or "")


def _ashby(c):
    r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{c['slug']}", headers=HEADERS, timeout=40)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        if not j.get("isListed", True):
            continue
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
        loc = ", ".join(filter(None, locs + [country]))
        yield Job(f"as:{c['slug']}:{j['id']}", c["name"], j["title"], loc, bool(j.get("isRemote")),
                  j["jobUrl"], j.get("applyUrl") or j["jobUrl"] + "/application",
                  j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")), j.get("publishedAt", ""), j.get("workplaceType") or "")


def _smartrecruiters(c):
    endpoint = f"https://api.smartrecruiters.com/v1/companies/{c['slug']}/postings"
    for offset in range(0, 300, 100):
        response = requests.get(endpoint, params={"limit": 100, "offset": offset}, headers=HEADERS, timeout=(5, 12))
        response.raise_for_status()
        postings = response.json().get("content") or []
        for item in postings:
            location = item.get("location") or {}
            place = ", ".join(filter(None, [location.get("city"), location.get("region"),
                                             "India" if location.get("country") == "in" else location.get("country")]))
            url = f"https://jobs.smartrecruiters.com/{c['slug']}/{item['id']}"
            yield Job(f"sr:{c['slug']}:{item['id']}", c["name"], item["name"], place,
                      bool(location.get("remote")), url, url, "", item.get("releasedDate", ""))
        if len(postings) < 100:
            break


def smartrecruiters_description(job_id):
    _, slug, identifier = job_id.split(":")
    if not all(re.fullmatch("[A-Za-z0-9_-]+", part) for part in (slug, identifier)):
        raise ValueError("Invalid SmartRecruiters job identifier")
    result = requests.get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{identifier}",
                          headers=HEADERS, timeout=(5, 12))
    result.raise_for_status()
    sections = result.json().get("jobAd", {}).get("sections", {})
    return "\n".join(html_to_text(section.get("text", "")) for section in sections.values())


def amazon_india(company):
    from urllib.parse import urljoin

    endpoint = "https://www.amazon.jobs/en/search.json"
    seen = set()
    for query in ("software development engineer", "software engineer", "intern", "machine learning"):
        for offset in range(0, 300, 50):
            response = requests.get(endpoint, params={"country": "IND", "base_query": query, "sort": "recent",
                                    "offset": offset, "result_limit": 50}, headers=HEADERS, timeout=(5, 10))
            response.raise_for_status()
            jobs = response.json().get("jobs") or []
            for item in jobs:
                identifier = item.get("id_icims") or item.get("id")
                if not identifier or identifier in seen or item.get("country_code") != "IND" or not item.get("job_path"):
                    continue
                seen.add(identifier)
                place = ", ".join(filter(None, (item.get("location"), "India")))
                description = "\n".join(html_to_text(item.get(field) or "") for field in ("description", "basic_qualifications"))
                url = urljoin(endpoint, item["job_path"])
                yield Job(f"amz:{identifier}", company["name"], item["title"], place,
                          "virtual" in place.lower() or "remote" in place.lower(), url, url,
                          description, item.get("posted_date") or "")
            if len(jobs) < 50:
                break


FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby, "smartrecruiters": _smartrecruiters}


def load_companies() -> list[dict]:
    initial = ((yaml.safe_load(COMPANIES_PATH.read_text()) or {}).get("companies") or [])
    configured = json.loads(COMPANIES_JSON_PATH.read_text()) if COMPANIES_JSON_PATH.exists() else []
    catalog = json.loads(BOARD_CATALOG.read_text())
    companies = list({company["name"].casefold(): company for company in initial + catalog + configured}.values())
    return companies


def active_companies():
    from .discover_boards import candidates_url

    companies = load_companies()
    report = COMPANIES_JSON_PATH.with_name("board_verification.json")
    if not report.exists() or datetime.now() - datetime.fromtimestamp(report.stat().st_mtime) > timedelta(days=7):
        return companies
    unavailable = {item["url"] for item in json.loads(report.read_text())
                   if item["status"] not in {"reachable", "open", "empty"}}
    return [company for company in companies if candidates_url(company) not in unavailable]



def add_companies(new: list[dict]) -> int:
    existing = load_companies()
    seen = {(c.get("ats"), c.get("slug")) for c in existing}
    added = [c for c in new if (c["ats"], c["slug"]) not in seen]
    if added and COMPANIES_JSON_PATH.exists():
        COMPANIES_JSON_PATH.write_text(json.dumps(existing + added, indent=2) + "\n")
    elif added:
        with COMPANIES_PATH.open("a") as f:
            for c in added:
                f.write(f"  - {{name: {c['name']!r}, ats: {c['ats']}, slug: {c['slug']}}}\n")
    return len(added)


def probe(slug: str) -> list[tuple[str, int]]:
    """Return [(ats, job_count)] for every ATS where this slug has a live board."""
    found = []
    for ats, fn in FETCHERS.items():
        try:
            n = sum(1 for _ in fn({"name": slug, "slug": slug}))
            if n:
                found.append((ats, n))
        except Exception:
            pass
    return found


def fetch_all(companies=None, progress=None) -> tuple[list[Job], list[str]]:
    companies = companies or load_companies()
    jobs, errors = [], []

    def run(c):
        return list(FETCHERS[c["ats"]](c))

    with cf.ThreadPoolExecutor(12) as ex:
        futs = {ex.submit(run, c): c for c in companies}
        for i, fut in enumerate(cf.as_completed(futs), 1):
            c = futs[fut]
            try:
                jobs.extend(fut.result())
            except Exception as e:
                errors.append(f"{c['name']}: {e}")
            if progress:
                progress(i, len(companies), c["name"])
    return jobs, errors
