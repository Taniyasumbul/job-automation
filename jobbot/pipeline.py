"""Search pipeline: fetch -> filter by profile -> score fit (Claude, or keywords as fallback)."""
import concurrent.futures as cf
import json
import os
import re
import random
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel

from . import career_watcher, db, india_jobs, jd_scorer, llm, sources, tracker
from .settings import load_settings
from .locations import SearchArea
from .profile import Profile

from .resume_parser import DATA_DIR, SHARED_DATA_DIR

LAST_SEARCH = DATA_DIR / "last_search.json"
CURRENT_MATCHES = LAST_SEARCH.with_name("current_matches.json")


def _contains(text: str, kw: str) -> bool:
    kw = kw.lower().strip()
    return bool(kw) and re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", text.lower()) is not None


def matches(job: sources.Job, p: Profile, *, defer_unknown_location: bool = False) -> tuple[bool, str]:
    title = job.title
    if jd_scorer.is_seniority_mismatch(title, p):
        return False, "seniority/title"
    if not any(_contains(title, k) if k != "get" else re.search(r"\bGET\b", title) for k in p.title_keywords):
        return False, "title"
    if any(_contains(title, k) for k in p.exclude_title_keywords):
        return False, "seniority/title"
    area = p.search_area or SearchArea(tuple(p.preferred_locations), "preferences", p.open_to_remote)
    if not (defer_unknown_location and not job.location) and not area.accepts(job.location, job.remote):
        return False, "location outside search area or unconfirmed"
    return True, ""


def _read_description(job: sources.Job) -> str:
    if job.id.startswith("y4w:"):
        return india_jobs.read_description(job.id)
    if job.id.startswith("gh:"):
        time.sleep(random.uniform(0.25, 0.6))
        return sources.greenhouse_description(job.id)
    if job.id.startswith("sr:"):
        return sources.smartrecruiters_description(job.id)
    if job.id.startswith("wd:"):
        from .workday import read_description

        return read_description(job.url)
    return career_watcher.read_description(job.url)


def _evaluate(job, profile, settings, allow_fetch=False, resolve_location=False):
    error = ""
    previously = None
    if resolve_location or (allow_fetch and not job.description):
        previously = db.get(job.id)
    try:
        if resolve_location and not job.location:
            if previously and previously["location"]:
                job.location, job.remote = previously["location"], bool(previously["remote"])
            else:
                job.description, job.location, job.remote = career_watcher.read_posting(job.url)
                db.set_listing_location(job.id, job.location, job.remote)
        passed, reason = matches(job, profile)
        if not passed:
            return jd_scorer.Assessment(0, reason, [], [], True), error
        if allow_fetch and not job.description:
            job.description = (previously["description"] if previously else "") or _read_description(job)
            if job.description and (not previously or job.description != previously["description"]):
                db.set_description(job.id, job.description)
        elif resolve_location and job.description:
            db.set_description(job.id, job.description)
    except Exception as exc:
        error = f"{job.company} / {job.title}: {str(exc).splitlines()[0]}"
    return jd_scorer.assess(job.title, job.description, profile, settings=settings), error


def _record(job, fit, threshold):
    passed = not fit.hard_mismatch and fit.score >= threshold
    db.set_score(job.id, fit.score, "eligible" if passed else "filtered", fit.reason, fit.matched, fit.missing)
    db.set_filter_status(job.id, passed)
    return passed


def _publish_json(path, value):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def rescore_stored(profile):
    settings = load_settings()
    with db.conn() as connection:
        rows = connection.execute("SELECT * FROM jobs").fetchall()
    counts = {"stored": len(rows), "eligible": 0, "missing_descriptions": 0}
    eligible = []
    for row in rows:
        job = sources.Job(row["id"], row["company"], row["title"], row["location"] or "",
                          bool(row["remote"]), row["url"], row["apply_url"], row["description"] or "", row["posted"])
        fit, _ = _evaluate(job, profile, settings)
        if _record(job, fit, settings.match_threshold):
            eligible.append(job.id)
        counts["missing_descriptions"] += fit.reason == "Job description unavailable"
    counts["eligible"] = len(eligible)
    _publish_json(CURRENT_MATCHES, eligible)
    return counts


def load_catalog_matches(profile):
    """Score cached public listings inside the account's automation workspace."""
    if DATA_DIR.resolve() == SHARED_DATA_DIR.resolve():
        raise ValueError("An account workspace is required.")
    catalog = SHARED_DATA_DIR / "jobs.db"
    if not catalog.is_file():
        return 0
    settings = load_settings()
    threshold = settings.match_threshold
    with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT id, company, title, location, remote, url, apply_url, description, posted "
            "FROM jobs WHERE length(trim(description)) > 0"
        ).fetchall()
    candidates = []
    for row in rows:
        job = sources.Job(*row)
        if not matches(job, profile)[0]:
            continue
        fit = jd_scorer.assess(job.title, job.description, profile, settings=settings)
        if not fit.hard_mismatch and fit.score >= threshold:
            candidates.append((job, fit))
    db.upsert_jobs(job for job, _ in candidates)
    current = dict.fromkeys(json.loads(CURRENT_MATCHES.read_text())) if CURRENT_MATCHES.exists() else {}
    for job, fit in candidates:
        row = db.get(job.id)
        if not row["description"]:
            db.set_description(job.id, job.description)
            db.set_listing_location(job.id, job.location, job.remote)
        elif (row["description"], row["location"], row["title"], bool(row["remote"])) != (
                job.description, job.location, job.title, bool(job.remote)):
            stored = sources.Job(row["id"], row["company"], row["title"], row["location"], bool(row["remote"]),
                                 row["url"], row["apply_url"], row["description"], row["posted"])
            fit, _ = _evaluate(stored, profile, settings)
        if _record(job, fit, threshold):
            current[job.id] = None
        else:
            current.pop(job.id, None)
    _publish_json(CURRENT_MATCHES, list(current))
    return len(current)


def run_search(profile: Profile, progress=print, cancelled=lambda: False) -> dict:
    settings = load_settings()
    companies = sources.active_companies()
    keep, reasons, errors, coverage = [], {}, [], []
    fetched = new = boards_checked = 0
    skipped = [] if career_watcher.BROWSER_AVAILABLE else [c for c in companies if career_watcher.needs_browser(c)]
    if skipped:
        companies = [c for c in companies if not career_watcher.needs_browser(c)]
        progress(f"Skipping {len(skipped)} career pages that need a browser; run the app locally to scan them.")
    providers = [(company["name"], career_watcher.discover, company) for company in companies]
    if profile.seniority == "intern_or_new_grad" and profile.search_area and profile.search_area.accepts("India", False):
        providers.insert(0, ("Youth4work India internships", india_jobs.discover, profile))

    def listings(discover, arguments):
        return list(discover(arguments))

    hosted = os.getenv("RENDER") == "true"
    with cf.ThreadPoolExecutor(max_workers=2 if hosted else 8) as pool, cf.ThreadPoolExecutor(max_workers=1 if hosted else 6) as details:
        futures = {pool.submit(listings, discover, arg): name for name, discover, arg in providers}
        for scanned, future in enumerate(cf.as_completed(futures), start=1):
            if cancelled():
                for pending in futures:
                    pending.cancel()
                break
            source_name = futures.pop(future)  # Free each source's listings once processed.
            entry = {"source": source_name, "listings": 0, "india_scope": 0, "matches": 0, "error": ""}
            try:
                jobs = future.result()
                entry["listings"] = len(jobs)
                fetched += len(jobs)
                new += db.upsert_jobs(jobs)
                work = {}
                location_checks = 0
                for job in jobs:
                    potentially_relevant, reason = matches(job, profile, defer_unknown_location=True)
                    if not potentially_relevant:
                        _record(job, jd_scorer.Assessment(0, reason, [], [], True), settings.match_threshold)
                        reasons[reason] = reasons.get(reason, 0) + 1
                        continue
                    resolve = (not job.location and ":" not in job.id and location_checks < 6)
                    location_checks += resolve
                    work[details.submit(_evaluate, job, profile, settings, True, resolve)] = job
                for finished in cf.as_completed(work):
                    job = work[finished]
                    fit, error = finished.result()
                    if error:
                        errors.append(error)
                    if _record(job, fit, settings.match_threshold):
                        keep.append(job.id)
                        entry["matches"] += 1
                    else:
                        reasons[fit.reason] = reasons.get(fit.reason, 0) + 1
                entry["india_scope"] = sum(profile.search_area.accepts(job.location, job.remote) for job in jobs) if profile.search_area else 0
                boards_checked += 1
            except Exception as exc:
                entry["error"] = str(exc).splitlines()[0]
                errors.append(f"{source_name}: {entry['error']}")
            coverage.append(entry)
            progress(f"Scanned {scanned}/{len(providers)} sources · {fetched} jobs checked · {len(set(keep))} matches · {source_name}")
    if cancelled():
        return {"cancelled": True}
    fresh = db.publish_new_matches(keep)
    _publish_json(CURRENT_MATCHES, list(dict.fromkeys(keep)))
    _publish_json(LAST_SEARCH, fresh)
    _publish_json(LAST_SEARCH.with_name("scan_sources.json"), coverage)
    tracker.export_applications()
    return {"fetched": fetched, "new": new, "matching": len(set(keep)), "filtered_out": reasons,
            "sources_checked": boards_checked, "fresh": len(fresh), "errors": errors}


def last_search_ids() -> list[str] | None:
    return json.loads(LAST_SEARCH.read_text()) if LAST_SEARCH.exists() else None


class CompanyGuess(BaseModel):
    name: str
    slug_guesses: list[str]


class CompanyGuesses(BaseModel):
    companies: list[CompanyGuess]


def discover_companies(p: Profile, n: int = 30, progress=print) -> list[dict]:
    """Ask Claude for more companies that fit, then keep only those with a live public job board."""
    known = ", ".join(c["name"] for c in sources.load_companies())
    prompt = (f"Suggest {n} well-regarded companies that hire {', '.join(p.target_roles)} at {p.seniority} level in "
              f"{', '.join(p.preferred_locations)}{' or remotely' if p.open_to_remote else ''}, and that likely post jobs on "
              f"Greenhouse, Lever or Ashby. Skip these (already tracked): {known}. For each give 1-3 likely board slugs "
              f"(lowercase, as in boards.greenhouse.io/<slug>, jobs.lever.co/<slug>, jobs.ashbyhq.com/<slug>).")
    guesses = llm.ask(prompt, CompanyGuesses, system="You know which hiring platforms tech companies use.", effort="low")
    found = []
    progress(f"Checking {len(guesses.companies)} suggested companies...")
    with cf.ThreadPoolExecutor(10) as ex:
        results = ex.map(lambda g: (g, [(s, sources.probe(s)) for s in dict.fromkeys(g.slug_guesses)]), guesses.companies)
        for g, tries in results:
            for slug, boards in tries:
                if boards:
                    ats, count = max(boards, key=lambda b: b[1])
                    found.append({"name": g.name, "ats": ats, "slug": slug, "jobs": count})
                    break
    added = sources.add_companies(found)
    progress(f"Verified {len(found)} companies, added {added} new ones to companies.yaml.")
    return found
