"""Command-line version (good for a daily scheduled run).

  python run.py profile path/to/resume.pdf   build the search profile from a resume
  python run.py rescore                                      re-evaluate stored listings
  python run.py search [--no-ai] [--max-ai 40]                fetch, filter, score; writes data/report.md
  python run.py status JOB_ID STATUS                          record an application outcome
  python run.py discover                                      find & verify more companies
  python run.py tailor JOB_ID                                 tailored resume PDF and grounded answers
  python run.py automate                                      search and open the top new match for review
  python run.py batch JOB_ID [JOB_ID ...]                    review applications one by one
  python run.py continuous [INTERVAL_MINUTES]                scan and prepare a local review queue
  python run.py watch INTERVAL_MINUTES                       keep monitoring career pages
  python run.py apply JOB_ID                                  open the form pre-filled (you submit)
"""
import sys
import json
import time
from datetime import date

from jobbot import db, pipeline, tracker
from jobbot.profile import build_profile, load_profile


def need_profile():
    p = load_profile()
    if not p:
        sys.exit("No profile yet: run  python run.py profile path/to/resume.pdf")
    return p


def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "profile":
        if not args:
            sys.exit("Provide the path to a resume PDF.")
        p = build_profile(args[0])
        db.reset_scores()
        print(p.model_dump_json(indent=2, exclude={"resume_text"}))
    elif cmd == "rescore":
        print(pipeline.rescore_stored(need_profile()))
    elif cmd == "catalog-matches":
        count = pipeline.load_catalog_matches(need_profile())
        print(f"Loaded catalog results · {count} active automation matches")
    elif cmd == "search":
        p = need_profile()
        stats = pipeline.run_search(p)
        rows = db.scored(ids=json.loads(pipeline.CURRENT_MATCHES.read_text()))
        lines = [f"# Job matches for {p.first_name} {p.last_name}, {date.today()}", "",
                 f"{stats['fetched']} jobs fetched, {stats['matching']} match.", "",
                 "| Score | Company | Title | Location | Status | ID |", "|---|---|---|---|---|---|"]
        lines += [f"| {r['score']} | {r['company']} | [{r['title']}]({r['url']}) | {r['location']} | {r['status']} | `{r['id']}` |"
                  for r in rows]
        out = db.DB_PATH.parent / "report.md"
        out.write_text("\n".join(lines) + "\n")
        for error in stats["errors"]:
            print("WARN", error)
        print(f"{stats['fetched']} listings checked across {stats['sources_checked']} sources. {stats['matching']} resume matches, {stats['fresh']} fresh.")
        print(f"Full report: {out}")
        if not stats["fetched"] and stats["errors"]:
            sys.exit("No listings were retrieved. Check the board errors above.")
    elif cmd == "continuous":
        from jobbot.automation import SCAN_INTERVAL_MINUTES, run_continuous

        intervals = [arg for arg in args if arg != "--supervised"]
        run_continuous(int(intervals[0]) if intervals else SCAN_INTERVAL_MINUTES,
                       supervised="--supervised" in args)
    elif cmd == "continuous-approved":
        from jobbot.automation import run_continuous

        run_continuous(supervised=True, hands_off=json.loads(args[0]))
    elif cmd == "watch":
        minutes = int(args[0]) if args else 60
        if minutes < 1:
            sys.exit("The monitoring interval must be at least one minute.")
        while True:
            print(pipeline.run_search(need_profile()), flush=True)
            time.sleep(minutes * 60)
    elif cmd == "automate":
        from jobbot.auto_apply import open_and_fill

        stats = pipeline.run_search(need_profile())
        print(stats)
        rows = [row for row in db.scored(ids=pipeline.last_search_ids()) if row["status"] == "new" and not row["id"].startswith("y4w:")]
        if rows:
            log = open_and_fill(rows[0]["id"], check="--check" in args)
            if "--check" in args:
                print("\n".join(log))
        else:
            print("No eligible new application to prepare.")
    elif cmd == "status":
        job_id, status = args
        if status not in db.STATUSES or db.get(job_id) is None:
            sys.exit("Unknown job ID or status.")
        db.set_status(job_id, status)
        tracker.export_applications()
    elif cmd == "discover":
        for c in pipeline.discover_companies(need_profile()):
            print(c)
    elif cmd == "tailor":
        from jobbot.tailor_engine import make_materials
        print(make_materials(args[0], need_profile()))
    elif cmd == "batch":
        from jobbot.auto_apply import open_and_fill

        for job_id in dict.fromkeys(args):
            open_and_fill(job_id)
    elif cmd == "approved-auto-submit":
        from jobbot.approved_submit import run_approved_batch

        approval = json.loads(args[0])
        run_approved_batch(approval["postings"], require_prepared=approval.get("requirePrepared", False))
    elif cmd == "apply":
        from jobbot.auto_apply import open_and_fill
        log = open_and_fill(args[0], check="--check" in args)
        if "--check" in args:
            print("\n".join(log))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    from jobbot import workspace_store

    try:
        main(sys.argv[1:])
    finally:
        workspace_store.save()
