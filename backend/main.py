"""
FastAPI backend for the Job Scraper.

Serves the scraped jobs and the lead-focused (contact-bearing) view from the
data/<portal>.json files, with filtering and export. Read-only: it never writes
to the data files (the scrapers/scheduler own those).

Run (ONE command runs everything — API + background scraper):
    .venv\\Scripts\\uvicorn backend.main:app --host 0.0.0.0 --port 8000
    .venv\\Scripts\\uvicorn backend.main:app --reload          # dev auto-reload

On startup the backend launches the round-robin scraper loop in a background
thread (one portal every ~10s, through the proxy). Set SCRAPER_AUTOSTART=0 in
.env to run the API alone. Use a single worker (the default); multiple workers
would start multiple scraper loops writing the same files.

Interactive docs once running: http://localhost:8000/docs
"""
from __future__ import annotations

import csv
import io
import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

import config
import run_scheduler
from backend import store

# --------------------------------------------------------------------- logging
logger = logging.getLogger("jobscraper.backend")


def _setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # Attach the same console + file handlers to both the backend logger and the
    # embedded scheduler logger, so scraper activity shows up in the same place.
    for lg in (logger, run_scheduler.logger):
        lg.setLevel(logging.INFO)
        if lg.handlers:                         # avoid duplicate handlers on reload
            continue
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        lg.addHandler(console)

        file_handler = logging.FileHandler(config.BACKEND_LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(fmt)
        lg.addHandler(file_handler)


# --------------------------------------------------------------------- lifespan
# Background scraper state (module-level so shutdown can reach it).
_scraper_stop = threading.Event()
_scraper_thread: "threading.Thread | None" = None


def _start_scraper() -> None:
    """Launch the round-robin scraper loop in a daemon background thread."""
    global _scraper_thread
    if _scraper_thread and _scraper_thread.is_alive():
        return
    _scraper_stop.clear()
    _scraper_thread = threading.Thread(
        target=run_scheduler.run_loop,
        kwargs={
            "stagger": config.SCHEDULE_STAGGER_SECONDS,
            "max_jobs": config.SCHEDULE_MAX_JOBS_PER_CYCLE,
            "rotation_pause": config.SCHEDULE_ROTATION_PAUSE_SECONDS,
            "stop_event": _scraper_stop,
        },
        name="scraper-loop",
        daemon=True,
    )
    _scraper_thread.start()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _setup_logging()
    portals = store.load_portals()
    total = sum(len(s.get("jobs", [])) for s in portals.values())
    logger.info("backend starting")
    logger.info("data dir: %s", config.DATA_DIR)
    logger.info("log file: %s", config.BACKEND_LOG_FILE)
    if portals:
        for name, s in sorted(portals.items()):
            logger.info("  portal %-14s %4d jobs (last run %s)",
                        name, len(s.get("jobs", [])), s.get("last_run"))
    else:
        logger.warning("  no data files found yet — scraper will populate them")
    logger.info("loaded %d portals, %d jobs total — API ready", len(portals), total)

    if config.SCRAPER_AUTOSTART:
        logger.info("auto-starting background scraper (SCRAPER_AUTOSTART=1)")
        _start_scraper()
    else:
        logger.info("background scraper disabled (SCRAPER_AUTOSTART=0) — API only")

    yield

    if _scraper_thread and _scraper_thread.is_alive():
        logger.info("stopping background scraper…")
        _scraper_stop.set()
        _scraper_thread.join(timeout=15)
    logger.info("backend shutting down")


app = FastAPI(
    title="Job Scraper API",
    description="Serves scraped tech jobs and client/lead data from freelance portals.",
    version="1.0.0",
    lifespan=lifespan,
)


# ------------------------------------------------------------ request logging
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    ms = (time.time() - start) * 1000
    logger.info("%s %s -> %d (%.0f ms)",
                request.method, request.url.path, response.status_code, ms)
    return response


# ---------------------------------------------------------------------- helpers
def _strip_raw(job: dict, include_raw: bool) -> dict:
    if include_raw:
        return job
    return {k: v for k, v in job.items() if k != "raw"}


# ----------------------------------------------------------------------- routes
@app.get("/", tags=["meta"])
def root():
    return {
        "service": "Job Scraper API",
        "version": "1.0.0",
        "endpoints": ["/health", "/scraper", "/portals", "/stats", "/jobs",
                      "/jobs/{portal}/{external_id}", "/leads",
                      "/export/jobs.json", "/export/leads.csv", "/docs"],
    }


@app.get("/health", tags=["meta"])
def health():
    portals = store.load_portals()
    return {
        "status": "ok",
        "portals": len(portals),
        "jobs": sum(len(s.get("jobs", [])) for s in portals.values()),
        "scraper_running": bool(_scraper_thread and _scraper_thread.is_alive()),
    }


@app.get("/scraper", tags=["meta"])
def scraper_status():
    return {
        "autostart": config.SCRAPER_AUTOSTART,
        "running": bool(_scraper_thread and _scraper_thread.is_alive()),
        "stagger_seconds": config.SCHEDULE_STAGGER_SECONDS,
        "max_jobs_per_hit": config.SCHEDULE_MAX_JOBS_PER_CYCLE,
        "proxy": config.masked_proxy(),
    }


@app.get("/portals", tags=["data"])
def portals():
    out = []
    for name, s in sorted(store.load_portals().items()):
        out.append({
            "portal": name,
            "jobs": len(s.get("jobs", [])),
            "last_run": s.get("last_run"),
        })
    return {"portals": out}


@app.get("/stats", tags=["data"])
def stats():
    jobs = store.all_jobs()
    per_portal: dict[str, dict] = {}
    for j in jobs:
        p = j.get("portal", "?")
        d = per_portal.setdefault(p, {"jobs": 0, "with_website": 0, "with_email": 0})
        d["jobs"] += 1
        if store._has_website(j):
            d["with_website"] += 1
        if store._has_email(j):
            d["with_email"] += 1
    return {
        "total_jobs": len(jobs),
        "jobs_with_website": sum(1 for j in jobs if store._has_website(j)),
        "jobs_with_email": sum(1 for j in jobs if store._has_email(j)),
        "leads": len(store.lead_rows()),
        "per_portal": per_portal,
    }


@app.get("/jobs", tags=["data"])
def list_jobs(
    portal: str | None = None,
    q: str | None = Query(None, description="search in title/description"),
    skill: str | None = None,
    category: str | None = None,
    has_website: bool | None = None,
    has_email: bool | None = None,
    include_raw: bool = False,
    limit: int = Query(config.API_DEFAULT_PAGE_SIZE, ge=1, le=config.API_MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
):
    jobs = store.filter_jobs(portal, q, skill, category, has_website, has_email)
    page = jobs[offset:offset + limit]
    return {
        "total": len(jobs),
        "count": len(page),
        "offset": offset,
        "limit": limit,
        "jobs": [_strip_raw(j, include_raw) for j in page],
    }


@app.get("/jobs/{portal}/{external_id}", tags=["data"])
def get_job(portal: str, external_id: str, include_raw: bool = True):
    for j in store.all_jobs():
        if j.get("portal") == portal and str(j.get("external_id")) == external_id:
            return _strip_raw(j, include_raw)
    return JSONResponse(status_code=404, content={"detail": "job not found"})


@app.get("/leads", tags=["leads"])
def leads(
    portal: str | None = None,
    has_email: bool | None = None,
    limit: int = Query(config.API_DEFAULT_PAGE_SIZE, ge=1, le=config.API_MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
):
    rows = store.lead_rows()
    if portal:
        rows = [r for r in rows if r["portal"] == portal]
    if has_email is not None:
        rows = [r for r in rows if bool(r["emails"]) == has_email]
    page = rows[offset:offset + limit]
    return {"total": len(rows), "count": len(page),
            "offset": offset, "limit": limit, "leads": page}


@app.get("/export/jobs.json", tags=["export"])
def export_jobs(portal: str | None = None, include_raw: bool = False):
    jobs = store.filter_jobs(portal=portal)
    return JSONResponse([_strip_raw(j, include_raw) for j in jobs])


@app.get("/export/leads.csv", tags=["export"])
def export_leads_csv(portal: str | None = None):
    rows = store.lead_rows()
    if portal:
        rows = [r for r in rows if r["portal"] == portal]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["portal", "title", "client_name", "country",
                     "websites", "emails", "posted_at", "url"])
    for r in rows:
        writer.writerow([
            r["portal"], r["title"], r["client_name"], r["country"],
            " | ".join(r["websites"]), " | ".join(r["emails"]),
            r["posted_at"], r["url"],
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=leads.csv"},
    )
