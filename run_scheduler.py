"""
24/7 scheduler (round-robin).

Hits ONE portal, waits SCHEDULE_STAGGER_SECONDS (default 10s), hits the next, and
cycles through all portals forever. With 5 portals and a 10s stagger, each portal
is refreshed roughly every 50 seconds. Every request is routed through the proxy
configured in .env (PROXY_URL).

Design goals:
  - Never stops on its own. Any error on one portal is caught and logged; the
    rotation continues to the next portal.
  - Incremental. Each hit pulls only the newest N jobs; de-dup means only new
    postings are added to data/<portal>.json.
  - Stops cleanly only on Ctrl+C.

Usage:
    .venv\\Scripts\\python run_scheduler.py
    .venv\\Scripts\\python run_scheduler.py --stagger 10   # seconds between portals
    .venv\\Scripts\\python run_scheduler.py --once         # one full rotation, then exit
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
import traceback
from datetime import datetime, timezone

import config
from scrapers import SCRAPERS

# When started standalone this logs via print(); when started by the backend it
# logs through this logger so lines land in the backend log file too.
logger = logging.getLogger("jobscraper.scheduler")


def _log(msg: str) -> None:
    if logger.handlers:                     # embedded in the backend
        logger.info(msg)
    else:                                   # standalone console
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{ts}] {msg}", flush=True)


def hit_portal(key: str, max_jobs: int) -> int:
    """Scrape one portal, save, return number of new jobs. Never raises."""
    try:
        scraper = SCRAPERS[key]()
        jobs = scraper.fetch_new(max_jobs=max_jobs)
        stats = scraper.save(jobs)
        _log(f"{key:14} pulled {len(jobs):>3} | new {stats['added']:>3} "
             f"| total {stats['total']:>4}")
        return stats["added"]
    except Exception as err:  # noqa: BLE001 - one portal must not stop the rotation
        _log(f"{key:14} ERROR: {err}")
        traceback.print_exc()
        return 0


def run_loop(stagger: int, max_jobs: int, once: bool = False,
             stop_event: "threading.Event | None" = None) -> int:
    """Round-robin scrape loop. Runs until `once` completes, stop_event is set,
    or KeyboardInterrupt. Safe to call from a background thread."""
    portals = sorted(SCRAPERS)
    _log(f"scheduler starting | portals: {', '.join(portals)}")
    _log(f"stagger: {stagger}s between portals | max-jobs/hit: {max_jobs}")
    _log(f"proxy: {config.masked_proxy() or 'NONE (direct)'}")

    def _stopping() -> bool:
        return stop_event is not None and stop_event.is_set()

    index = 0
    rotation_added = 0
    try:
        while not _stopping():
            portal = portals[index % len(portals)]
            rotation_added += hit_portal(portal, max_jobs)
            index += 1

            if index % len(portals) == 0:          # completed a full rotation
                _log(f"--- rotation complete: {rotation_added} new job(s) ---")
                rotation_added = 0
                if once:
                    break

            # interruptible sleep so shutdown is near-instant
            if stop_event is not None:
                if stop_event.wait(max(0, stagger)):
                    break
            else:
                time.sleep(max(0, stagger))
    except KeyboardInterrupt:
        _log("stopped by user (Ctrl+C) — exiting cleanly")
    if _stopping():
        _log("scheduler stopped — backend shutting down")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="24/7 round-robin job scraper")
    parser.add_argument("--stagger", type=int,
                        default=config.SCHEDULE_STAGGER_SECONDS,
                        help="seconds to wait between portal requests")
    parser.add_argument("--max-jobs", type=int,
                        default=config.SCHEDULE_MAX_JOBS_PER_CYCLE,
                        help="newest jobs pulled per portal per hit")
    parser.add_argument("--once", action="store_true",
                        help="run one full rotation (each portal once) then exit")
    args = parser.parse_args(argv)
    return run_loop(args.stagger, args.max_jobs, once=args.once)


if __name__ == "__main__":
    sys.exit(main())
