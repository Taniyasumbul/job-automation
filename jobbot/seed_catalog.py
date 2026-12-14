"""Populate a fresh deployment's shared catalog from public ATS feeds."""
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing

from . import career_watcher, db, resume_parser, sources


def fetch(company):
    if company["ats"] == "greenhouse":
        time.sleep(random.uniform(0.6, 1.4))
        return list(sources._greenhouse(company, include_content=True))
    return list(career_watcher.discover(company))


def main(*, if_empty=False):
    if resume_parser.DATA_DIR.resolve() != resume_parser.SHARED_DATA_DIR.resolve():
        raise SystemExit("Run this command with the shared data directory.")
    if if_empty:
        with closing(db.conn()) as connection:
            if connection.execute("SELECT 1 FROM jobs LIMIT 1").fetchone():
                return
    imported = 0
    companies = [company for company in sources.active_companies()
                 if company.get("ats") in sources.FETCHERS and company.get("slug")]
    with ThreadPoolExecutor(max_workers=4) as workers:
        pending = {workers.submit(fetch, company): company["name"] for company in companies}
        for task in as_completed(pending):
            name = pending[task]
            try:
                jobs = task.result()
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f"{name}: {error}", flush=True)
                continue
            count = db.upsert_jobs(jobs) if jobs else 0
            imported += count
            print(f"{name}: {count} new listings", flush=True)
    print(f"Catalog seed finished: {imported} new listings.", flush=True)


if __name__ == "__main__":
    main(if_empty="--if-empty" in sys.argv[1:])
