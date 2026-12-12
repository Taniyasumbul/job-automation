"""Read public Workday Candidate Experience job listings."""
import random
import time
from urllib.parse import unquote, urlsplit

import requests

from .locations import SearchArea
from .sources import HEADERS, Job, html_to_text

INDIA = SearchArea(("India",), "resume", True, ("India",))


def _board(url):
    parsed = urlsplit(url)
    if not (parsed.hostname or "").endswith(".myworkdayjobs.com"):
        raise ValueError("Expected an official Workday board")
    parts = parsed.path.strip("/").split("/")
    if parts and len(parts[0]) == 5 and parts[0][2] == "-":
        parts.pop(0)
    if not parts or not parts[0]:
        raise ValueError("Workday site is missing")
    base = f"https://{parsed.hostname}"
    endpoint = f"{base}/wday/cxs/{parsed.hostname.split('.')[0]}/{parts[0]}"
    return base, parts, endpoint


def _query(endpoint, offset=0, term="", facets=None):
    time.sleep(random.uniform(0.15, 0.35))
    reply = requests.post(
        f"{endpoint}/jobs",
        json={"limit": 20, "offset": offset, "searchText": term, "appliedFacets": facets or {}},
        headers=HEADERS, timeout=(5, 10),
    )
    reply.raise_for_status()
    return reply.json()


def _location_facets(facets):
    country = {}
    locations = {}
    for facet in facets:
        for value in facet.get("values", []):
            if value.get("values"):
                children = _location_facets([value])
                for param, ids in children.items():
                    target = country if any(child.get("descriptor", "").strip().casefold() == "india"
                                            for child in value["values"]) else locations
                    target.setdefault(param, []).extend(ids)
                continue
            name = value.get("descriptor", "").strip()
            identifier = value.get("id")
            parameter = facet.get("facetParameter")
            if not name or not identifier or not parameter:
                continue
            if name.casefold() == "india" or "country" in parameter.casefold():
                if name.casefold() == "india":
                    country.setdefault(parameter, []).append(identifier)
            elif "locat" in (parameter + facet.get("descriptor", "")).casefold() and INDIA.accepts(name, False):
                locations.setdefault(parameter, []).append(identifier)
    return country or locations


def _workplace(listed, path):
    if INDIA.accepts(listed, False):
        return listed
    segment = unquote(path.split("/")[2]) if path.count("/") >= 3 else ""
    cleaned = segment.replace("-", " ").replace("_", " ")
    if INDIA.accepts(cleaned, False):
        return cleaned
    return listed


def probe(company):
    _, _, endpoint = _board(company["url"])
    return _query(endpoint).get("total", 0)


def discover(company):
    base, parts, endpoint = _board(company["url"])
    initial = _query(endpoint)
    facets = _location_facets(initial.get("facets", []))
    term = "" if facets else "India"
    page = _query(endpoint, term=term, facets=facets)
    total = page.get("total", 0)
    seen = set()
    for offset in range(0, min(total, 1000), 20):
        if offset:
            page = _query(endpoint, offset, term=term, facets=facets)
        postings = page.get("jobPostings") or []
        if not postings:
            break
        for item in postings:
            stem = item.get("externalPath", "")
            if not stem.startswith("/job/") or stem in seen or not item.get("title"):
                continue
            seen.add(stem)
            location = _workplace(item.get("locationsText") or "", stem)
            if not INDIA.accepts(location, "remote" in location.casefold()):
                if not facets:
                    continue
                # A country-filtered result can use “N locations” or omit the city.
                location = f"{location}, India" if location else "India"
            url = f"{base}/{parts[0]}{stem}"
            identifier = (item.get("bulletFields") or [stem.rsplit("/", 1)[-1]])[0]
            yield Job(f"wd:{urlsplit(base).hostname.split('.')[0]}:{identifier}", company["name"], item["title"],
                      location, "remote" in location.casefold(), url, url, "", item.get("postedOn") or "")


def read_description(url):
    _, parts, endpoint = _board(url)
    suffix = "/".join(parts[1:])
    if not suffix.startswith("job/"):
        raise ValueError("Invalid Workday posting URL")
    time.sleep(random.uniform(0.15, 0.35))
    reply = requests.get(f"{endpoint}/{suffix}", headers=HEADERS, timeout=(5, 10))
    reply.raise_for_status()
    info = reply.json().get("jobPostingInfo") or {}
    return html_to_text(info.get("jobDescription") or "")
