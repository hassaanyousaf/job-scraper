"""
PeoplePerHour scraper (freelance marketplace, UK/global, English).

Access: server-rendered HTML (no JSON API, no login needed — the payment wall is
only for sending proposals).
  GET https://www.peopleperhour.com/freelance-jobs/technology-programming?sort=latest&page=N

Each listing card exposes solid client data: buyer name (first name + initial),
the buyer's profile URL (a stable lead identifier), budget, proposal count,
location and a preview of the job description (mined for website/email).
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

import config
from scrapers.base import BaseScraper
from utils.client_extract import mine_description

_ID_RE = re.compile(r"-(\d+)/?$")
_PROPOSALS_RE = re.compile(r"(\d+)\s+proposal", re.IGNORECASE)
_EXPIRES_RE = re.compile(r"Expires in\s+(\d+)", re.IGNORECASE)
_AGO_RE = re.compile(r"([\w ]+?\bago)", re.IGNORECASE)


class PeoplePerHourScraper(BaseScraper):
    name = "peopleperhour"

    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        jobs: list[dict] = []
        seen: set[str] = set()
        page = 1

        while len(jobs) < max_jobs:
            params = {"sort": "latest", "page": page}
            html = self.get_text(config.PPH_JOBS_URL, params=params)
            soup = BeautifulSoup(html, "lxml")
            cards = [
                li for li in soup.select('li[class*="list__item"]')
                if li.select_one('[class*="item__title"]')
            ]
            if not cards:
                break

            print(f"  [{self.name}] page {page}: {len(cards)} cards")

            new_this_page = 0
            for card in cards:
                job = self._parse_card(card)
                if not job or job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                new_this_page += 1
                jobs.append(job)
                if len(jobs) >= max_jobs:
                    break

            if new_this_page == 0:   # no new jobs on this page -> stop
                break
            page += 1

        return jobs

    # --------------------------------------------------------------- parsing
    def _parse_card(self, card) -> dict | None:
        job_link = card.find("a", href=re.compile(r"/freelance-jobs/.+-\d+"))
        if not job_link:
            return None
        url = job_link["href"]
        m = _ID_RE.search(url)
        external_id = m.group(1) if m else url

        title_el = card.select_one('[class*="item__title"]')
        title = title_el.get_text(" ", strip=True) if title_el else None

        # preview description = the longest paragraph-ish text in the card
        desc = ""
        for p in card.find_all(["p", "div"]):
            t = p.get_text(" ", strip=True)
            if len(t) > len(desc) and not t.lower().startswith("by "):
                desc = t
        # trim the title/meta out if they leaked in
        if title and desc.startswith(title):
            desc = desc[len(title):].strip()

        price_el = card.select_one('[class*="card__price"]')
        budget = price_el.get_text(" ", strip=True) if price_el else None
        currency = None
        if budget:
            cm = re.search(r"[£$€]", budget)
            currency = {"£": "GBP", "$": "USD", "€": "EUR"}.get(cm.group()) if cm else None

        tags = [s.get_text(strip=True)
                for s in card.select('[class*="etiquettes"]') if s.get_text(strip=True)]

        footer = card.select_one('[class*="card__footer"]')
        footer_txt = footer.get_text(" ", strip=True) if footer else ""
        posted = (_AGO_RE.search(footer_txt).group(1).strip()
                  if _AGO_RE.search(footer_txt) else None)
        proposals = (int(_PROPOSALS_RE.search(footer_txt).group(1))
                     if _PROPOSALS_RE.search(footer_txt) else None)
        expires_days = (int(_EXPIRES_RE.search(footer_txt).group(1))
                        if _EXPIRES_RE.search(footer_txt) else None)
        location = "Remote" if "remote" in footer_txt.lower() else None

        # buyer / client
        user_link = card.find("a", href=re.compile(r"/freelancer/"))
        buyer_profile = user_link["href"] if user_link else None
        buyer_slug = buyer_profile.rstrip("/").split("/")[-1] if buyer_profile else None
        name_el = card.select_one('[class*="card__username"]')
        buyer_name = name_el.get_text(" ", strip=True) if name_el else None
        if buyer_name:
            buyer_name = re.sub(r"^by\s+", "", buyer_name, flags=re.IGNORECASE).strip()

        client = {
            "buyer_name": buyer_name,                 # first name + initial
            "buyer_profile_url": buyer_profile,        # stable lead identifier
            "buyer_slug": buyer_slug,
            "location": location,
            "is_company": None,
            **mine_description(desc),
        }

        return {
            "portal": self.name,
            "external_id": external_id,
            "url": url,
            "title": title,
            "description": desc,
            "posted_at": None,
            "posted_relative": posted,
            "type": None,
            "budget": budget,
            "currency": currency,
            "skills": [],
            "categories": ["technology-programming"],
            "tags": tags,
            "proposals": proposals,
            "expires_in_days": expires_days,
            "client": client,
            "scraped_at": self._now_iso(),
            "raw": None,
        }
