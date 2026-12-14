"""Populate a fresh deployment's shared catalog from public ATS feeds."""
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing

from . import career_watcher, db, jd_scorer, resume_parser, sources, workday

ENTERPRISE_FEEDS = {"workday", "amazon"}
SEED_MARKER = "public-catalog-enterprise-v1.ready"


def fetch(company):
    if company["ats"] == "greenhouse":
        time.sleep(random.uniform(0.6, 1.4))
        return list(sources._greenhouse(company, include_content=True))
    jobs = list(career_watcher.discover(company))
    if company["ats"] == "workday":
        early_career = [job for job in jobs if jd_scorer.EARLY_CAREER.search(job.title)]
        for job in early_career[:8]:
            try:
                job.description = workday.read_description(job.url)
            except (OSError, ValueError) as error:
                print(f"{company['name']}: could not read {job.id}: {error}", flush=True)
    return jobs


def main(*, if_empty=False):
    if resume_parser.DATA_DIR.resolve() != resume_parser.SHARED_DATA_DIR.resolve():
        raise SystemExit("Run this command with the shared data directory.")
    marker = resume_parser.DATA_DIR / SEED_MARKER
    if if_empty and marker.exists():
        with closing(db.conn()) as connection:
            if connection.execute("SELECT 1 FROM jobs LIMIT 1").fetchone():
                return
    imported = 0
    enterprise_available = False
    companies = [company for company in sources.active_companies()
                 if (company.get("ats") in sources.FETCHERS and company.get("slug"))
                 or company.get("ats") in ENTERPRISE_FEEDS]
    # Render instances have 512 MB shared with the web server and visitor workers.
    with ThreadPoolExecutor(max_workers=1 if os.getenv("RENDER") == "true" else 4) as workers:
        pending = {workers.submit(fetch, company): company for company in companies}
        for task in as_completed(pending):
            # Pop so each finished feed (often thousands of full descriptions) is freed once stored.
            company = pending.pop(task)
            name = company["name"]
            try:
                jobs = task.result()
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f"{name}: {error}", flush=True)
                continue
            count = db.upsert_jobs(jobs) if jobs else 0
            if company["ats"] in ENTERPRISE_FEEDS and jobs:
                enterprise_available = True
            imported += count
            print(f"{name}: {count} new listings", flush=True)
    if enterprise_available:
        marker.touch()
    print(f"Catalog seed finished: {imported} new listings.", flush=True)


if __name__ == "__main__":
    main(if_empty="--if-empty" in sys.argv[1:])
