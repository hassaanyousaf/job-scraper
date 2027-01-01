"""
Job Scraper runner.

Usage:
    py run.py                      # run all portals, default job cap
    py run.py --portal freelancer  # run one portal
    py run.py --max-jobs 50        # cap jobs pulled per portal

Results are written to data/<portal>.json (no database).
"""
from __future__ import annotations

import argparse
import sys

import config
from scrapers import SCRAPERS


def run_portal(key: str, max_jobs: int) -> None:
    scraper_cls = SCRAPERS[key]
    scraper = scraper_cls()
    print(f"\n=== {key.upper()} ===")
    jobs = scraper.fetch_new(max_jobs=max_jobs)
    stats = scraper.save(jobs)

    # quick lead summary
    with_site = sum(1 for j in jobs if j["client"].get("websites_in_text"))
    with_email = sum(1 for j in jobs if j["client"].get("emails_in_text"))
    with_handle = sum(1 for j in jobs if j["client"].get("handles_in_text"))

    print(f"  pulled this run : {len(jobs)}")
    print(f"  new jobs added  : {stats['added']}")
    print(f"  total in file   : {stats['total']}")
    print(f"  jobs w/ website in description : {with_site}")
    print(f"  jobs w/ email   in description : {with_email}")
    print(f"  jobs w/ handle  in description : {with_handle}")
    print(f"  saved to        : {stats['path']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-portal job scraper")
    parser.add_argument(
        "--portal",
        choices=sorted(SCRAPERS),
        help="Run a single portal (default: all)",
    )
    parser.add_argument(
        "--max-jobs",
        type=int,
        default=config.DEFAULT_MAX_JOBS,
        help=f"Max jobs per portal (default {config.DEFAULT_MAX_JOBS})",
    )
    args = parser.parse_args(argv)

    portals = [args.portal] if args.portal else sorted(SCRAPERS)
    for key in portals:
        try:
            run_portal(key, args.max_jobs)
        except Exception as err:  # noqa: BLE001
            print(f"  [{key}] ERROR: {err}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
