"""
Freelancer.com scraper.

Source: the public JSON API behind "Browse Projects"
  GET https://www.freelancer.com/api/projects/0.1/projects/active/

We filter server-side to the tech skill set (jobs[]=<skillId>), newest first,
and pull every client-related selector. Logged out, Freelancer anonymizes the
project owner (no name / website / email), so the client signal we capture is:
  - billing country (currency.country) and language
  - any location the feed exposes
  - owner reputation/status IF the response ever includes it (users{} map)
  - everything self-disclosed in the job description (website / email / handles)

Each stored job keeps the full original payload under "raw" so nothing is lost.
"""
from __future__ import annotations

import config
from scrapers.base import BaseScraper
from utils.client_extract import mine_description


class FreelancerScraper(BaseScraper):
    name = "freelancer"

    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        jobs: list[dict] = []
        seen: set[str] = set()
        offset = 0
        page_size = min(config.DEFAULT_PAGE_SIZE, max_jobs)

        while len(jobs) < max_jobs:
            params = {
                "jobs[]": config.FREELANCER_TECH_SKILL_IDS,
                "limit": page_size,
                "offset": offset,
                **config.FREELANCER_SELECTORS,
            }
            data = self.get_json(config.FREELANCER_API, params)
            result = data.get("result", {}) or {}
            projects = result.get("projects", []) or []
            users = result.get("users", {}) or {}
            total = result.get("total_count")

            if not projects:
                break

            print(f"  [{self.name}] fetched {len(projects)} projects "
                  f"(offset {offset}, total available ~{total})")

            for project in projects:
                job = self._normalize(project, users)
                if job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                jobs.append(job)
                if len(jobs) >= max_jobs:
                    break

            offset += len(projects)
            if total is not None and offset >= total:
                break

        return jobs

    # ------------------------------------------------------------ normalize
    def _normalize(self, p: dict, users: dict) -> dict:
        currency = p.get("currency") or {}
        budget = p.get("budget") or {}
        description = p.get("description") or p.get("preview_description") or ""

        skills, categories = [], set()
        for job in p.get("jobs", []) or []:
            skills.append(job.get("name"))
            cat = (job.get("category") or {}).get("name")
            if cat:
                categories.add(cat)

        seo_url = p.get("seo_url")
        url = f"https://www.freelancer.com/projects/{seo_url}" if seo_url else None

        # Owner reputation/status only present when the feed exposes it (e.g.
        # authenticated runs). Logged out this map is empty.
        owner_id = p.get("owner_id") or p.get("owner_id_new")
        owner = users.get(str(owner_id)) if owner_id else None

        client = {
            "owner_id": owner_id,
            "billing_country": currency.get("country"),
            "language": p.get("language"),
            "location": self._clean_location(p.get("location")),
            # populated only if the API returns owner details:
            "username": (owner or {}).get("username"),
            "display_name": (owner or {}).get("public_name") or (owner or {}).get("display_name"),
            "country": ((owner or {}).get("location") or {}).get("country", {}).get("name")
            if owner else None,
            "reputation": (owner or {}).get("reputation"),
            "status": (owner or {}).get("status"),
            # lead signals mined from the description text:
            **mine_description(description),
        }

        return {
            "portal": self.name,
            "external_id": str(p.get("id")),
            "url": url,
            "title": p.get("title"),
            "description": description,
            "posted_at": self._ts_to_iso(p.get("time_submitted") or p.get("submitdate")),
            "updated_at": self._ts_to_iso(p.get("time_updated")),
            "type": p.get("type"),                       # fixed / hourly
            "budget_min": budget.get("minimum"),
            "budget_max": budget.get("maximum"),
            "currency": currency.get("code"),
            "skills": [s for s in skills if s],
            "categories": sorted(categories),
            "bid_count": (p.get("bid_stats") or {}).get("bid_count"),
            "avg_bid": (p.get("bid_stats") or {}).get("bid_avg"),
            "featured": p.get("featured"),
            "urgent": p.get("urgent"),
            "client": client,
            "scraped_at": self._now_iso(),
            "raw": p,
        }

    @staticmethod
    def _clean_location(loc: dict | None) -> dict | None:
        if not loc:
            return None
        country = (loc.get("country") or {}).get("name")
        city = loc.get("city")
        if not country and not city:
            return None
        return {
            "country": country,
            "city": city,
            "administrative_area": loc.get("administrative_area"),
        }
