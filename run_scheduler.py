"""
24/7 scheduler (round-robin).

Hits ONE portal, waits SCHEDULE_STAGGER_SECONDS (default 10s), hits the next, and
cycles through all portals. After a full rotation (every portal hit once) it rests
SCHEDULE_ROTATION_PAUSE_SECONDS (default 600s = 10 min) before the next rotation.
With 6 portals, a 10s stagger and a 600s pause, each portal is refreshed about once
every ~11 minutes. Every request is routed through the proxy configured in .env
(PROXY_URL).

Design goals:
  - Never stops on its own. Any error on one portal is caught and logged; the
    rotation continues to the next portal.
  - Incremental. Each hit pulls only the newest N jobs; de-dup means only new
    postings are added to data/<portal>.json.
  - Stops cleanly only on Ctrl+C.

Usage:
    .venv\\Scripts\\python run_scheduler.py
    .venv\\Scripts\\python run_scheduler.py --stagger 10   # seconds between portals
    .venv\\Scripts\\python run_scheduler.py --pause 600    # seconds to rest after each rotation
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


def _sleep(seconds: int, stop_event: "threading.Event | None") -> bool:
    """Sleep up to `seconds`. Returns True if a stop was requested during it."""
    seconds = max(0, seconds)
    if stop_event is not None:
        return stop_event.wait(seconds)      # wakes instantly on shutdown
    time.sleep(seconds)
    return False


def _fmt_duration(seconds: int) -> str:
    """600 -> '10m0s', 95 -> '1m35s', 40 -> '40s'."""
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    return f"{m}m{s}s" if m else f"{s}s"


def _rest_with_heartbeat(total_seconds: int, heartbeat: int,
                         stop_event: "threading.Event | None") -> bool:
    """Idle for `total_seconds`, logging an 'alive' heartbeat every `heartbeat`
    seconds with a countdown to the next rotation. Returns True if stopped."""
    if heartbeat <= 0:                       # heartbeat disabled -> one plain sleep
        return _sleep(total_seconds, stop_event)

    remaining = total_seconds
    while remaining > 0:
        nap = min(heartbeat, remaining)
        if _sleep(nap, stop_event):
            return True
        remaining -= nap
        if remaining > 0:
            _log(f"heartbeat OK | scraper alive, idle | "
                 f"next rotation in {_fmt_duration(remaining)}")
    return False


def run_loop(stagger: int, max_jobs: int, once: bool = False,
             stop_event: "threading.Event | None" = None,
             rotation_pause: "int | None" = None) -> int:
    """Round-robin scrape loop. Runs until `once` completes, stop_event is set,
    or KeyboardInterrupt. Safe to call from a background thread.

    After each full rotation (every portal hit once) it rests `rotation_pause`
    seconds before the next rotation; 0 means rotate continuously.
    """
    if rotation_pause is None:
        rotation_pause = config.SCHEDULE_ROTATION_PAUSE_SECONDS
    portals = sorted(SCRAPERS)
    _log(f"scheduler starting | portals: {', '.join(portals)}")
    _log(f"stagger: {stagger}s between portals | pause after rotation: "
         f"{rotation_pause}s | max-jobs/hit: {max_jobs}")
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
                if rotation_pause > 0:
                    _log(f"rotation done - resting {_fmt_duration(rotation_pause)} "
                         f"before next rotation")
                    if _rest_with_heartbeat(rotation_pause,
                                            config.SCHEDULE_HEARTBEAT_SECONDS,
                                            stop_event):
                        break
                    _log("rest over - starting next rotation")
                    continue            # skip the per-portal stagger; rotation already rested

            # interruptible per-portal stagger (shutdown-aware)
            if _sleep(stagger, stop_event):
                break
    except KeyboardInterrupt:
        _log("stopped by user (Ctrl+C) - exiting cleanly")
    if _stopping():
        _log("scheduler stopped - backend shutting down")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="24/7 round-robin job scraper")
    parser.add_argument("--stagger", type=int,
                        default=config.SCHEDULE_STAGGER_SECONDS,
                        help="seconds to wait between portal requests")
    parser.add_argument("--pause", type=int,
                        default=config.SCHEDULE_ROTATION_PAUSE_SECONDS,
                        help="seconds to rest after each full rotation (0 = continuous)")
    parser.add_argument("--max-jobs", type=int,
                        default=config.SCHEDULE_MAX_JOBS_PER_CYCLE,
                        help="newest jobs pulled per portal per hit")
    parser.add_argument("--once", action="store_true",
                        help="run one full rotation (each portal once) then exit")
    args = parser.parse_args(argv)
    return run_loop(args.stagger, args.max_jobs, once=args.once,
                    rotation_pause=args.pause)


if __name__ == "__main__":
    sys.exit(main())
