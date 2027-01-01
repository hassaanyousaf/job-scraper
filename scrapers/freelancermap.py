"""
freelancermap.com scraper.

freelancermap is an IT/tech freelance & contractor project marketplace
(Nürnberg, Germany; English + German). Posters are companies and recruiting
agencies hiring for contract/freelance IT work — so the "client" here is a
named COMPANY, which makes it a strong lead source.

Access: server-rendered HTML, logged out.
  - Listing:  GET /projects/<category>
              Shows the ~22 newest projects (pagination is ignored without an
              account). Each card carries the client company name, title,
              project URL, location, work setting, type and posting time.
  - Detail:   GET /project/<slug>
              Carries a full schema.org JobPosting JSON-LD block with the title,
              complete description, ISO datePosted / validThrough, employmentType,
              hiringOrganization (company name), jobLocation and the numeric id.
              To keep load low we only fetch the detail page for NEW projects.

No client email/phone is exposed logged out (that is gated behind a paid
account). Any website/email disclosed inside the description text is mined via
utils.client_extract, exactly like the other portals.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

import config
from scrapers.base import BaseScraper
from utils.client_extract import mine_description

_PROJECT_HREF_RE = re.compile(r"^/project/")


class FreelancermapScraper(BaseScraper):
    name = "freelancermap"

    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        known = self.existing_ids()
        jobs: list[dict] = []
        seen: set[str] = set()

        for category in config.FREELANCERMAP_CATEGORIES:
            if len(jobs) >= max_jobs:
                break
            url = f"{config.FREELANCERMAP_BASE}/projects/{category}"
            html = self.get_text(url)
            soup = BeautifulSoup(html, "lxml")
            cards = self._find_cards(soup)
            print(f"  [{self.name}] {category}: {len(cards)} projects")

            for card in cards:
                job = self._parse_card(card, category)
                if not job or job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                # enrich only brand-new projects with the detail JobPosting
                if job["external_id"] not in known:
                    self._enrich_detail(job)
                jobs.append(job)
                if len(jobs) >= max_jobs:
                    break

        return jobs

    # --------------------------------------------------------------- parsing
    def _find_cards(self, soup) -> list:
        """Each project's title anchor; we climb to its card for the rest."""
        anchors = soup.select('a[data-testid="title"]')
        cards = []
        for a in anchors:
            href = a.get("href", "")
            if _PROJECT_HREF_RE.match(href):
                cards.append(a)
        return cards

    def _parse_card(self, title_anchor, category: str) -> dict | None:
        href = title_anchor.get("href", "")
        if not href.startswith("/project/"):
            return None
        slug = href[len("/project/"):].strip("/")
        if not slug:
            return None
        external_id = slug                       # stable, unique per posting
        job_url = config.FREELANCERMAP_BASE + href

        card = title_anchor.find_parent(class_="project-card") or title_anchor.parent

        def pick(selector, attr=None):
            el = card.select_one(selector) if card else None
            if not el:
                return None
            val = el.get(attr) if attr else el.get_text(strip=True)
            return val.strip() if isinstance(val, str) else val

        company = pick('[class*="project-card-company"] span') or pick('[class*="company-name"] span')
        city = pick('[data-id="project-card-city"]')
        country = pick('[data-id="project-card-country"]')
        work_setting = pick('[data-testid="remoteInPercent"]')
        emp_type = pick('[data-testid="type"]')
        beginning = pick('[data-testid="beginningText"]')
        created_time = pick('[data-testid="created"]')

        location = ", ".join(p for p in (city, country) if p) or None

        return {
            "portal": self.name,
            "external_id": external_id,
            "url": job_url,
            "title": title_anchor.get_text(strip=True),
            "description": None,                 # filled by _enrich_detail (new only)
            "posted_at": None,                   # authoritative ISO from detail JSON-LD
            "posted_relative": created_time,     # card only shows time-of-day
            "valid_through": None,
            "type": emp_type,                    # usually "Freelance"
            "work_setting": work_setting,        # Remote / On-site / hybrid %
            "starts": beginning,
            "salary": None,
            "location": location,
            "skills": [],
            "categories": [category],
            "client": {
                "company_name": company,         # CLIENT COMPANY — visible logged out
                "is_company": True,
                "country": country,
                "emails_in_text": [],
                "websites_in_text": [],
                "handles_in_text": {},
            },
            "scraped_at": self._now_iso(),
            "raw": None,
        }

    def _enrich_detail(self, job: dict) -> None:
        try:
            html = self.get_text(job["url"])
        except Exception as err:  # noqa: BLE001
            print(f"    [{self.name}] detail fetch failed for {job['external_id']}: {err}")
            return
        posting = self._extract_jobposting(html)
        if not posting:
            return

        job["raw"] = posting

        if posting.get("datePosted"):
            job["posted_at"] = posting["datePosted"]
        if posting.get("validThrough"):
            job["valid_through"] = posting["validThrough"]

        emp = posting.get("employmentType")
        if emp:
            job["type"] = ", ".join(emp) if isinstance(emp, list) else str(emp)

        org = posting.get("hiringOrganization") or {}
        if isinstance(org, dict) and org.get("name"):
            job["client"]["company_name"] = org["name"]

        ident = posting.get("identifier") or {}
        if isinstance(ident, dict) and ident.get("value"):
            job["client"]["project_id"] = str(ident["value"])

        loc = posting.get("jobLocation")
        parsed_loc = self._location_text(loc)
        if parsed_loc:
            job["location"] = parsed_loc

        desc_html = posting.get("description") or ""
        description = self._html_to_text(desc_html)
        job["description"] = description or job.get("description")
        if description:
            job["client"].update(mine_description(description))

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _extract_jobposting(html: str) -> dict | None:
        """Return the first schema.org JobPosting JSON-LD block, if present."""
        blocks = re.findall(
            r'<script type="application/ld\+json">(.*?)</script>', html, re.DOTALL
        )
        for b in blocks:
            try:
                data = json.loads(b)
            except json.JSONDecodeError:
                continue
            candidates = data if isinstance(data, list) else [data]
            for c in candidates:
                if isinstance(c, dict) and c.get("@type") == "JobPosting":
                    return c
        return None

    @staticmethod
    def _location_text(loc) -> str | None:
        if not loc:
            return None
        items = loc if isinstance(loc, list) else [loc]
        parts = []
        for it in items:
            addr = (it or {}).get("address") or {}
            locality = addr.get("addressLocality")
            country = addr.get("addressCountry")
            piece = ", ".join(p for p in (locality, country) if p)
            if piece:
                parts.append(piece)
        return " | ".join(dict.fromkeys(parts)) or None

    @staticmethod
    def _html_to_text(html: str) -> str:
        if not html:
            return ""
        return BeautifulSoup(html, "lxml").get_text("\n", strip=True)
