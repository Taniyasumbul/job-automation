"""Discover listings from configured ATS boards and public career pages."""
import hashlib
import os
import random
import re
import time
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit, urlunsplit

from .sources import FETCHERS, Job

ATS_HOSTS = {
    "greenhouse.io": "greenhouse", "lever.co": "lever", "ashbyhq.com": "ashby",
    "myworkdayjobs.com": "workday", "smartrecruiters.com": "smartrecruiters",
    "wellfound.com": "wellfound",
}
JOB_PATH = re.compile(
    r"/(?:jobs?|job-postings?|positions?|vacancies|job-details?|vacancy|requisition)/[^/]+"
    r"|/jobdetail(?:\?|/)|[?&](?:jobId|jobReqId|requisitionId|job_id)=",
    re.I,
)


def ats_type(url: str) -> str:
    host = urlsplit(url).hostname or ""
    return next((ats for domain, ats in ATS_HOSTS.items()
                 if host == domain or host.endswith("." + domain)), "career_page")


# Chromium does not fit in a 512 MB Render instance. After upgrading the plan, set JOBBOT_BROWSER=1.
BROWSER_AVAILABLE = os.getenv("JOBBOT_BROWSER", "0" if os.getenv("RENDER") == "true" else "1") == "1"


def needs_browser(company: dict) -> bool:
    """Whether discovering this company's listings requires rendering its career page."""
    return not (company.get("ats") in {"amazon", "workday"} or ats_type(company.get("url", "")) == "workday"
                or (company.get("ats") in FETCHERS and company.get("slug")))


@contextmanager
def _browser_page():
    if not BROWSER_AVAILABLE:
        raise RuntimeError("Browser-rendered career pages are skipped on the hosted plan")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser.new_page()


def _navigate(page, url):
    time.sleep(random.uniform(0.6, 1.4))
    page.goto(url, wait_until="domcontentloaded", timeout=14000)
    try:
        page.wait_for_load_state("networkidle", timeout=2200)
    except Exception:
        pass
    if (re.search(r"just a moment|access denied|verify you are human", page.title(), re.I)
        or page.locator('iframe[src*="captcha"]:visible, [id*="captcha"]:visible').count()):
        raise RuntimeError("CAPTCHA requires human review")


def discover(company: dict):
    if company.get("ats") == "amazon":
        from .sources import amazon_india

        yield from amazon_india(company)
        return
    if company.get("ats") == "workday" or ats_type(company.get("url", "")) == "workday":
        from .workday import discover as workday_discover

        yield from workday_discover(company)
        return
    if company.get("ats") in FETCHERS and company.get("slug"):
        time.sleep(random.uniform(0.6, 1.4))
        yield from FETCHERS[company["ats"]](company)
        return

    with _browser_page() as page:
        _navigate(page, company["url"])
        if page.locator('a[href*="/job/"], a[href*="/jobs/"], a[href*="jobId="], [data-automation-id="jobTitle"]').count() == 0:
            try:
                page.locator('a[href*="/job/"], a[href*="/jobs/"], a[href*="jobId="], [data-automation-id="jobTitle"]').first.wait_for(
                    state="attached", timeout=2600,
                )
            except Exception:
                pass
        seen = set()
        for index in range(4):
            for frame in page.frames:
                if frame.is_detached():
                    continue
                try:
                    links = frame.locator("a[href]").evaluate_all(
                        """links => links.map(a => {
                        const card = a.closest('li, article, tr, [data-job-id], [class*=job-card], [class*=job-tile], [class*=job-listing]')
                          || a.parentElement?.parentElement;
                        const title = a.querySelector('h2,h3,[class*=title i]')?.innerText || a.innerText;
                        const location = card?.querySelector('[class*=location i], [data-automation-id*=location i], [data-testid*=location i], [itemprop=jobLocation]')?.innerText;
                        return {url: a.href, title: title.trim(), location: (location || '').trim()};
                        })"""
                    )
                except Exception:
                    if frame.is_detached():
                        continue
                    raise
                for link in links:
                    parsed = urlsplit(link["url"])
                    url = urlunsplit(parsed._replace(fragment=""))
                    if parsed.scheme not in ("http", "https") or url in seen or not link["title"]:
                        continue
                    if not JOB_PATH.search(url) and ats_type(url) not in {"ashby", "lever", "smartrecruiters"}:
                        continue
                    if url == page.url or re.fullmatch(r"/(?:en(?:-[a-z]{2})?/)?(?:jobs?|careers?)/(?:search|search-results|results|all|job-openings)/?", parsed.path, re.I):
                        continue
                    seen.add(url)
                    identifier = hashlib.sha256(url.encode()).hexdigest()[:24]
                    yield Job(identifier, company["name"], link["title"], link["location"],
                              "remote" in link["location"].lower(), url, url, "", "")
            more = page.get_by_role("button", name=re.compile(r"^(load more|show more|next(?: page)?)$", re.I)).or_(
                page.get_by_role("link", name=re.compile(r"^(next(?: page)?|load more)$", re.I))
            ).first
            if not more.is_visible() or not more.is_enabled():
                if index == 0 and not seen:
                    listings_link = page.get_by_role("link", name=re.compile(
                        r"^(?:view|search|find|browse|explore)(?: all| open| current| available)? (?:jobs|opportunities|openings|roles)$", re.I
                    )).first
                    if listings_link.is_visible():
                        destination = urljoin(page.url, listings_link.get_attribute("href") or "")
                        if destination != page.url and (
                            urlsplit(destination).hostname == urlsplit(page.url).hostname or ats_type(destination) != "career_page"
                        ):
                            _navigate(page, destination)
                            continue
                break
            page.wait_for_timeout(random.randint(700, 1400))
            next_url = more.get_attribute("href")
            if next_url and urlsplit(next_url).hostname == urlsplit(page.url).hostname:
                _navigate(page, next_url)
            else:
                more.click(timeout=3500)
                page.wait_for_timeout(1000)


def _structured_posting(page) -> dict:
    import json

    for raw in page.locator('script[type="application/ld+json"]').all_text_contents():
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        entries = value if isinstance(value, list) else value.get("@graph", [value]) if isinstance(value, dict) else []
        for entry in entries:
            if isinstance(entry, dict) and entry.get("@type") == "JobPosting":
                return entry
    return {}


def read_posting(url: str) -> tuple[str, str, bool]:
    from .sources import html_to_text

    with _browser_page() as page:
        _navigate(page, url)
        posting = _structured_posting(page)
        address_entries = posting.get("jobLocation") or []
        if isinstance(address_entries, dict):
            address_entries = [address_entries]
        remote = posting.get("jobLocationType") == "TELECOMMUTE"
        places = []
        for entry in address_entries:
            address = entry.get("address") or {}
            if not isinstance(address, dict):
                continue
            country = address.get("addressCountry", "")
            if isinstance(country, dict):
                country = country.get("name", "")
            if country == "IN":
                country = "India"
            places.extend(filter(None, (address.get("addressLocality"), address.get("addressRegion"), country)))
        restrictions = posting.get("applicantLocationRequirements") or []
        if isinstance(restrictions, dict):
            restrictions = [restrictions]
        places.extend(entry.get("name") for entry in restrictions if entry.get("name"))
        if not places:
            location = page.locator('[data-automation-id="locations"], [itemprop="jobLocation"]').first
            if location.count():
                places.append(location.inner_text(timeout=3000))
        description = posting.get("description")
        if not description:
            main = page.locator('[data-automation-id="jobPostingDescription"], main, [role=main], article').first
            description = (main if main.count() else page.locator("body")).inner_text(timeout=6000)
        else:
            description = html_to_text(description)
        return description, ", ".join(dict.fromkeys(places)), remote


def read_description(url: str) -> str:
    return read_posting(url)[0]
