"""Validate public career sources and add catalog employers by name."""
import argparse
import concurrent.futures
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests


def candidates_url(company):
    if company.get("url"):
        return company["url"]
    slug = quote(company["slug"], safe="")
    return {
        "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        "lever": f"https://api.lever.co/v0/postings/{slug}?mode=json",
        "ashby": f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
        "smartrecruiters": f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1",
    }[company["ats"]]


def validate(company):
    url = candidates_url(company)
    try:
        if company.get("ats") == "workday":
            from .workday import probe

            count = probe(company)
            return {"name": company["name"], "url": url, "status": "open" if count else "empty", "listings": count}
        response = requests.get(url, timeout=(6, 12), headers={"User-Agent": "ResumeJobSearch/1.0"}, stream=True)
        with response:
            if response.ok and company.get("ats") in {"greenhouse", "lever", "ashby", "smartrecruiters"}:
                payload = response.json()
                if isinstance(payload, dict) and "jobs" in payload:
                    count = len(payload["jobs"])
                elif isinstance(payload, list):
                    count = len(payload)
                elif isinstance(payload, dict) and "totalFound" in payload:
                    count = payload["totalFound"]
                else:
                    return {"name": company["name"], "url": url, "status": "invalid feed"}
                return {"name": company["name"], "url": url, "status": "open" if count else "empty", "listings": count}
            status = "reachable" if response.ok else f"HTTP {response.status_code}"
            return {"name": company["name"], "url": url, "status": status}
    except (requests.RequestException, ValueError) as error:
        return {"name": company["name"], "url": url, "status": str(error)}


def add_by_name(name: str):
    from .sources import BOARD_CATALOG, load_companies, COMPANIES_JSON_PATH

    companies = load_companies()
    if any(item["name"].casefold() == name.strip().casefold() for item in companies):
        return f"{name} is already monitored."
    catalog = json.loads(BOARD_CATALOG.read_text())
    match = next((item for item in catalog if item["name"].casefold() == name.strip().casefold()), None)
    if match is None:
        # Probe only public ATS names. Require a matching company identity where available.
        slug = "".join(character.lower() for character in name if character.isascii() and character.isalnum())
        if not slug:
            raise ValueError("Enter a company name.")
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{slug}"
        response = requests.get(endpoint, timeout=(5, 10))
        response.raise_for_status()
        original = response.json().get("name", "")
        if "".join(c.lower() for c in original if c.isascii() and c.isalnum()) != slug:
            raise ValueError("A public board could not be confirmed for that company name.")
        match = {"name": name.strip(), "ats": "greenhouse", "slug": slug}
    if validate(match)["status"] not in {"reachable", "open", "empty"}:
        raise ValueError("The company board is currently unavailable.")
    COMPANIES_JSON_PATH.write_text(json.dumps(companies + [match], indent=2) + "\n")
    return f"Added {match['name']}."


def main():
    from .sources import load_companies
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?")
    parser.add_argument("--verify", type=Path, metavar="REPORT")
    args = parser.parse_args()
    if args.name:
        print(add_by_name(args.name))
    if args.verify:
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            report = list(pool.map(validate, load_companies()))
        args.verify.write_text(json.dumps(report, indent=2) + "\n")
        print(f"{sum(item['status'] in {'open','reachable'} for item in report)}/{len(report)} sources reachable or serving live listings")


if __name__ == "__main__":
    main()
