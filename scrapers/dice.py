"""
Dice.com scraper.

IMPORTANT: Dice is a tech JOB BOARD, not a freelance marketplace. Posters are
hiring companies and (mostly) staffing agencies/recruiters — the "client" here
is a company, not an individual with a task. It is the best source of a real
company NAME (clean field) and occasionally a recruiter apply-email.

Access: server-rendered HTML.
  - Listing:  GET https://www.dice.com/jobs?q=<query>&page=N
              34 job cards per page, parsed from data-testid markup.
  - Detail:   GET https://www.dice.com/job-detail/<uuid>
              full description (mined for website/email). To keep load low we
              only fetch the detail page for jobs we have not stored before.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

import config
from scrapers.base import BaseScraper
from utils.client_extract import mine_description

_SALARY_RE = re.compile(r"(per year|per hour|/yr|/hr|USD|\$|\bk\b)", re.IGNORECASE)
_UUID_RE = re.compile(r"/job-detail/([0-9a-f-]{36})")


class DiceScraper(BaseScraper):
    name = "dice"

    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        known = self.existing_ids()
        jobs: list[dict] = []
        seen: set[str] = set()
        page = 1

        while len(jobs) < max_jobs:
            params = {"q": config.DICE_QUERY, "page": page,
                      "pageSize": config.DICE_PAGE_SIZE}
            html = self.get_text(config.DICE_JOBS_URL, params=params)
            soup = BeautifulSoup(html, "lxml")
            cards = soup.select('[data-testid="job-card"]')
            if not cards:
                break

            print(f"  [{self.name}] page {page}: {len(cards)} cards")

            new_this_page = 0
            for card in cards:
                job = self._parse_card(card)
                if not job or job["external_id"] in seen:
                    continue            # skip feed-shift duplicates across pages
                seen.add(job["external_id"])
                new_this_page += 1
                # enrich only brand-new jobs with the detail-page description
                if job["external_id"] not in known:
                    self._enrich_detail(job)
                jobs.append(job)
                if len(jobs) >= max_jobs:
                    break

            if new_this_page == 0:       # nothing new -> stop paginating
                break
            page += 1

        return jobs

    # --------------------------------------------------------------- parsing
    def _parse_card(self, card) -> dict | None:
        title_el = card.select_one('[data-testid="job-search-job-detail-link"]')
        if not title_el:
            return None
        href = title_el.get("href", "")
        m = _UUID_RE.search(href)
        external_id = m.group(1) if m else href
        job_url = "https://www.dice.com" + href if href.startswith("/") else href

        company_el = card.select_one('[data-testid="job-card-company-name"]')
        company = company_el.get_text(strip=True) if company_el else None

        profile_el = card.select_one('a[href^="/company-profile/"]')
        company_profile_url = (
            "https://www.dice.com" + profile_el["href"] if profile_el else None
        )

        # location + posted sit in a text-sm paragraph, bullet-separated
        loc, posted = None, None
        loc_candidates = [
            p for p in card.select('p[class*="text-sm"]')
            if p.get("data-testid") != "job-card-company-name"
        ]
        loc_el = loc_candidates[0] if loc_candidates else None
        if loc_el:
            parts = re.split(r"\s*[•·\u2022]\s*", loc_el.get_text(" ", strip=True))
            parts = [p for p in parts if p]
            if parts:
                loc = parts[0]
                if len(parts) > 1:
                    posted = parts[-1]

        # employment type + salary live in text-xs paragraphs
        emp_type, salary = None, None
        for p in card.select('p[class*="text-xs"]'):
            txt = p.get_text(" ", strip=True)
            if not txt:
                continue
            if _SALARY_RE.search(txt) and re.search(r"\d", txt):
                salary = txt
            else:
                emp_type = txt

        badge = card.select_one('[data-testid="locationTypeBadge"]')
        work_setting = badge.get_text(strip=True) if badge else None

        return {
            "portal": self.name,
            "external_id": external_id,
            "url": job_url,
            "title": title_el.get_text(strip=True),
            "description": None,            # filled by _enrich_detail for new jobs
            "posted_at": None,
            "posted_relative": posted,
            "type": emp_type,               # Full-time / Contract / etc.
            "salary": salary,
            "location": loc,
            "work_setting": work_setting,   # Remote / Hybrid / On-site
            "skills": [],
            "categories": ["tech-job-board"],
            "client": {
                "company_name": company,
                "company_profile_url": company_profile_url,
                "is_company": True,         # Dice posters are always companies
                "emails_in_text": [],
                "websites_in_text": [],
                "handles_in_text": {},
            },
            "scraped_at": self._now_iso(),
            "raw": None,                    # Dice has no single JSON payload per job
        }

    def _enrich_detail(self, job: dict) -> None:
        try:
            html = self.get_text(job["url"])
        except Exception as err:  # noqa: BLE001
            print(f"    [{self.name}] detail fetch failed for {job['external_id']}: {err}")
            return
        soup = BeautifulSoup(html, "lxml")
        desc_el = soup.select_one('div[class*="[&_p]:mb-4"]')
        description = desc_el.get_text("\n", strip=True) if desc_el else None
        job["description"] = description
        if description:
            mined = mine_description(description)
            job["client"].update(mined)
