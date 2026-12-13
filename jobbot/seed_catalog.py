"""Populate a fresh deployment's shared catalog from public ATS feeds."""
from . import career_watcher, db, resume_parser, sources


def main():
    if resume_parser.DATA_DIR.resolve() != resume_parser.SHARED_DATA_DIR.resolve():
        raise SystemExit("Run this command with the shared data directory.")

    imported = 0
    for company in sources.active_companies():
        ats = company.get("ats")
        if ats not in sources.FETCHERS or not company.get("slug"):
            continue
        try:
            feed = (sources._greenhouse(company, include_content=True)
                    if ats == "greenhouse" else career_watcher.discover(company))
            count = db.upsert_jobs(feed)
        except (OSError, ValueError, KeyError) as error:
            print(f"{company['name']}: {error}", flush=True)
            continue
        imported += count
        print(f"{company['name']}: {count} new listings", flush=True)
    print(f"Catalog seed finished: {imported} new listings.")


if __name__ == "__main__":
    main()
