"""
Workana scraper (freelance marketplace, Latin America + global, English feed).

The listing page is a JS SPA, but it is backed by a JSON endpoint that responds
when the request carries an XHR header:

    GET https://www.workana.com/en/jobs?category=it-programming&page=N
    header: X-Requested-With: XMLHttpRequest   ->   application/json

Response shape: result["results"]["results"] is a list of projects. Several
fields arrive as small HTML snippets (title, country, profileLogo), so we strip
tags to get clean values.

Client data logged out: author initials, country, rating, payment-verified, and
an isCompany flag. No name/website/email as fields — those come from mining the
description text.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

import config
from scrapers.base import BaseScraper
from utils.client_extract import mine_description


def _strip_html(value: str | None) -> str | None:
    if not value:
        return None
    text = BeautifulSoup(value, "lxml").get_text(" ", strip=True)
    return text or None


def _country_from_html(value: str | None) -> str | None:
    """country field is an <a><img title="Myanmar" class="flag flag-mm"></a>."""
    if not value:
        return None
    soup = BeautifulSoup(value, "lxml")
    img = soup.find("img")
    if img and img.get("title"):
        return img["title"]
    return _strip_html(value)


class WorkanaScraper(BaseScraper):
    name = "workana"

    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        jobs: list[dict] = []
        seen: set[str] = set()
        page = 1

        while len(jobs) < max_jobs:
            params = {"category": config.WORKANA_CATEGORY, "page": page}
            data = self.get_json(
                config.WORKANA_JOBS_URL,
                params=params,
                headers=config.WORKANA_XHR_HEADERS,
            )
            block = (data.get("results") or {})
            projects = block.get("results") or []
            total = (block.get("resultDescription") or {}).get("count")

            if not projects:
                break

            print(f"  [{self.name}] page {page}: {len(projects)} projects "
                  f"(total available ~{total})")

            new_this_page = 0
            for project in projects:
                job = self._normalize(project)
                if not job["external_id"] or job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                new_this_page += 1
                jobs.append(job)
                if len(jobs) >= max_jobs:
                    break

            if new_this_page == 0:
                break
            page += 1

        return jobs

    # ------------------------------------------------------------ normalize
    def _normalize(self, p: dict) -> dict:
        slug = p.get("slug")
        url = f"https://www.workana.com/job/{slug}" if slug else None
        description = p.get("description") or p.get("shortDescription") or ""

        skills = [s.get("anchorText") for s in (p.get("skills") or []) if s.get("anchorText")]

        # totalBids / publishedDate arrive as text like "Bids: 14" / "Published: 5 hours ago"
        bids_raw = p.get("totalBids") or ""
        bid_match = re.search(r"\d+", bids_raw)
        bid_count = int(bid_match.group()) if bid_match else None

        rating = (p.get("rating") or {}).get("value")

        client = {
            "author_name": _strip_html(p.get("authorName")),      # initials logged out
            "is_company": p.get("isCompany"),
            "country": _country_from_html(p.get("country")),
            "rating": rating,
            "payment_verified": p.get("hasVerifiedPaymentMethod"),
            "client_plan": p.get("projectClientPlanLabel"),
            **mine_description(description),
        }

        return {
            "portal": self.name,
            "external_id": slug,
            "url": url,
            "title": _strip_html(p.get("title")),
            "description": description,
            "posted_at": None,                       # only relative text ("5 hours ago")
            "posted_relative": _strip_html(p.get("publishedDate") or p.get("postedDate")),
            "type": "hourly" if p.get("isHourly") else "fixed",
            "budget": p.get("budget"),               # text, e.g. "USD 50 - 100"
            "currency": None,
            "skills": skills,
            "categories": [config.WORKANA_CATEGORY],
            "bid_count": bid_count,
            "is_urgent": p.get("isUrgent"),
            "deadline": p.get("deadline"),
            "client": client,
            "scraped_at": self._now_iso(),
            "raw": p,
        }
