"""
Read-only data access for the backend.

The scrapers write data/<portal>.json continuously. This module reads those
files and caches them per-file, reloading automatically when a file's mtime
changes (so the API always serves fresh data without restarting).
"""
from __future__ import annotations

import glob
import json
import os

import config

# path -> (mtime, parsed store)
_cache: dict[str, tuple[float, dict]] = {}


def _portal_files() -> list[str]:
    return sorted(glob.glob(str(config.DATA_DIR / "*.json")))


def _read(path: str) -> dict:
    mtime = os.path.getmtime(path)
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    _cache[path] = (mtime, data)
    return data


def load_portals() -> dict[str, dict]:
    """portal name -> full store dict."""
    out = {}
    for path in _portal_files():
        try:
            store = _read(path)
        except (json.JSONDecodeError, OSError):
            continue
        name = store.get("portal") or os.path.splitext(os.path.basename(path))[0]
        out[name] = store
    return out


def all_jobs() -> list[dict]:
    jobs: list[dict] = []
    for store in load_portals().values():
        jobs.extend(store.get("jobs", []))
    return jobs


def _has_website(job: dict) -> bool:
    c = job.get("client", {}) or {}
    return bool(c.get("websites_in_text") or c.get("company_website"))


def _has_email(job: dict) -> bool:
    c = job.get("client", {}) or {}
    return bool(c.get("emails_in_text"))


def filter_jobs(
    portal: str | None = None,
    q: str | None = None,
    skill: str | None = None,
    category: str | None = None,
    has_website: bool | None = None,
    has_email: bool | None = None,
) -> list[dict]:
    jobs = all_jobs()
    if portal:
        jobs = [j for j in jobs if j.get("portal") == portal]
    if has_website is not None:
        jobs = [j for j in jobs if _has_website(j) == has_website]
    if has_email is not None:
        jobs = [j for j in jobs if _has_email(j) == has_email]
    if q:
        ql = q.lower()
        jobs = [j for j in jobs
                if ql in (j.get("title") or "").lower()
                or ql in (j.get("description") or "").lower()]
    if skill:
        sl = skill.lower()
        jobs = [j for j in jobs
                if any(sl in (s or "").lower() for s in (j.get("skills") or []))]
    if category:
        cl = category.lower()
        jobs = [j for j in jobs
                if any(cl in str(c or "").lower() for c in (j.get("categories") or []))]
    # newest first
    jobs.sort(key=lambda j: j.get("posted_at") or j.get("scraped_at") or "", reverse=True)
    return jobs


def lead_rows() -> list[dict]:
    """Flattened contact-centric view: only jobs that disclosed a website/email."""
    rows = []
    for j in all_jobs():
        if not (_has_website(j) or _has_email(j)):
            continue
        c = j.get("client", {}) or {}
        websites = list(c.get("websites_in_text") or [])
        if c.get("company_website"):
            websites.append(c["company_website"])
        rows.append({
            "portal": j.get("portal"),
            "title": j.get("title"),
            "url": j.get("url"),
            "posted_at": j.get("posted_at"),
            "client_name": c.get("company_name") or c.get("display_name")
            or c.get("buyer_name") or c.get("author_name"),
            "country": c.get("country") or c.get("billing_country") or c.get("prefecture"),
            "websites": sorted(set(websites)),
            "emails": sorted(set(c.get("emails_in_text") or [])),
        })
    rows.sort(key=lambda r: r.get("posted_at") or "", reverse=True)
    return rows
