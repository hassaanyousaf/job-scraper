"""
CrowdWorks scraper (crowdworks.jp — Japan's largest freelance marketplace).

NOTE: CrowdWorks is Japan-domestic. All job text, client names and company
profiles are in Japanese; budgets are JPY. Only useful if the Japanese market is
a target (outreach would need Japanese).

Access: Vue SPA, but the search state is embedded as JSON in
    <div id="vue-container" data="{...HTML-escaped JSON...}">
  - Listing: GET https://crowdworks.jp/public/jobs/group/development?page=N
             -> searchResult.job_offers[]  (50 per page)
  - Employer profile (richest client data — company name + free-text profile that
    often names the company and sometimes a website):
             GET https://crowdworks.jp/public/employers/<user_id>
             -> employer_profile_json + employer_profile_summary_json
    Fetched only for jobs we have not stored before (keeps load down).
"""
from __future__ import annotations

import html as htmllib
import json
import re

from bs4 import BeautifulSoup

import config
from scrapers.base import BaseScraper
from utils.client_extract import mine_description

_VUE_RE = re.compile(r'id="vue-container"[^>]*\sdata="([^"]*)"')

# Selectors for the full job body on the detail page (/public/jobs/<id>), which is
# server-rendered HTML (no vue-container). First match wins.
_DETAIL_SELECTORS = (".job_offer_detail_table", ".cw-section.detail_information")


def _parse_vue_container(html_text: str) -> dict | None:
    m = _VUE_RE.search(html_text)
    if not m:
        return None
    return json.loads(htmllib.unescape(m.group(1)))


class CrowdWorksScraper(BaseScraper):
    name = "crowdworks"

    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        known = self.existing_ids()
        jobs: list[dict] = []
        seen: set[str] = set()
        page = 1

        while len(jobs) < max_jobs:
            html_text = self.get_text(config.CROWDWORKS_JOBS_URL, params={"page": page})
            data = _parse_vue_container(html_text)
            offers = (((data or {}).get("searchResult") or {}).get("job_offers")) or []
            if not offers:
                break

            print(f"  [{self.name}] page {page}: {len(offers)} job offers")

            new_this_page = 0
            for offer in offers:
                job = self._normalize(offer)
                if job["external_id"] in seen:
                    continue            # skip feed-shift duplicates across pages
                seen.add(job["external_id"])
                new_this_page += 1
                if job["external_id"] not in known:
                    self._enrich_detail(job)      # full job body (listing only has a digest)
                    self._enrich_employer(job)
                jobs.append(job)
                if len(jobs) >= max_jobs:
                    break

            if new_this_page == 0:
                break
            page += 1

        return jobs

    # ------------------------------------------------------------ normalize
    def _normalize(self, o: dict) -> dict:
        jo = o.get("job_offer") or {}
        payment = o.get("payment") or {}
        client = o.get("client") or {}

        fixed = payment.get("fixed_price_payment") or {}
        hourly = payment.get("hourly_payment") or {}
        budget_min = fixed.get("min_budget") or hourly.get("min_budget")
        budget_max = fixed.get("max_budget") or hourly.get("max_budget")

        skills = jo.get("skills") or []
        if isinstance(skills, list):
            skills = [s.get("name") if isinstance(s, dict) else s for s in skills]

        jid = str(jo.get("id"))
        user_id = client.get("user_id")
        description = jo.get("description_digest") or ""

        client_block = {
            "user_id": user_id,
            "username": client.get("username"),
            "is_employer_certification": client.get("is_employer_certification"),
            "profile_url": f"https://crowdworks.jp/public/employers/{user_id}" if user_id else None,
            # filled by _enrich_employer for new jobs:
            "display_name": None,
            "company_name": None,
            "company_profile_text": None,
            "company_website": None,
            "prefecture": None,
            "identity_verified": None,
            "is_certified_employer": None,
            "is_official_account": None,
            "job_offer_count": None,
            "member_since": None,
            **mine_description(description),
        }

        return {
            "portal": self.name,
            "external_id": jid,
            "url": f"https://crowdworks.jp/public/jobs/{jid}",
            "title": jo.get("title"),
            "description": description,          # replaced with full body by _enrich_detail
            "description_digest": description,   # the short listing preview, always kept
            "posted_at": jo.get("last_released_at"),
            "expires_on": jo.get("expired_on"),
            "type": "hourly" if hourly else "fixed",
            "budget_min": budget_min,
            "budget_max": budget_max,
            "currency": "JPY",
            "skills": [s for s in skills if s],
            "categories": [jo.get("category_id")],
            "status": jo.get("status"),
            "login_required": jo.get("is_login_required"),
            "client": client_block,
            "scraped_at": self._now_iso(),
            "raw": o,
        }

    def _enrich_detail(self, job: dict) -> None:
        """Fetch the job detail page and replace the short listing digest with the
        full job body, re-mining it for any client website/email/handle.

        Called only for jobs we have not stored before, so the extra request is
        paid once per job, never on re-scrapes.
        """
        jid = job["external_id"]
        try:
            html_text = self.get_text(f"https://crowdworks.jp/public/jobs/{jid}")
        except Exception as err:  # noqa: BLE001 - detail failure must not drop the job
            print(f"    [{self.name}] detail fetch failed for {jid}: {err}")
            return

        soup = BeautifulSoup(html_text, "lxml")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()

        el = None
        for sel in _DETAIL_SELECTORS:
            el = soup.select_one(sel)
            if el:
                break
        if el is None:
            return                              # keep the digest already in place

        body = el.get_text("\n", strip=True)
        if not body or len(body) <= len(job.get("description") or ""):
            return                              # nothing richer than the digest

        job["description"] = body

        # re-mine the full body; merge anything new into the client block
        mined = mine_description(body)
        c = job["client"]
        for key in ("emails_in_text", "websites_in_text"):
            c[key] = sorted(set(c.get(key, [])) | set(mined.get(key, [])))
        handles = mined.get("handles_in_text") or {}
        if handles:
            c.setdefault("handles_in_text", {}).update(handles)

    def _enrich_employer(self, job: dict) -> None:
        uid = job["client"].get("user_id")
        if not uid:
            return
        try:
            html_text = self.get_text(f"https://crowdworks.jp/public/employers/{uid}")
        except Exception as err:  # noqa: BLE001
            print(f"    [{self.name}] employer fetch failed for {uid}: {err}")
            return
        data = _parse_vue_container(html_text)
        if not data:
            return

        eu = ((data.get("employer_profile_json") or {}).get("employer_user")) or {}
        summ = data.get("employer_profile_summary_json") or {}
        company_profile = summ.get("company_profile") or {}
        profile_text = company_profile.get("description")
        website = company_profile.get("url")

        c = job["client"]
        c["display_name"] = eu.get("display_name")
        c["company_name"] = eu.get("display_name")   # best structured company name
        c["company_profile_text"] = profile_text
        c["company_website"] = website
        c["prefecture"] = eu.get("prefecture_name")
        c["identity_verified"] = eu.get("identity_verified")
        c["is_certified_employer"] = eu.get("is_certified_employer")
        c["is_official_account"] = eu.get("is_official_account")
        c["job_offer_count"] = eu.get("job_offer_achievement_count")
        c["member_since"] = eu.get("created_at")

        # mine the company profile free-text too (best source of name/URL/email)
        if profile_text:
            mined = mine_description(profile_text)
            for key in ("emails_in_text", "websites_in_text"):
                merged = sorted(set(c.get(key, [])) | set(mined.get(key, [])))
                c[key] = merged
            if website and website not in c["websites_in_text"]:
                c["websites_in_text"].append(website)
            handles = mined.get("handles_in_text") or {}
            if handles:
                c.setdefault("handles_in_text", {}).update(handles)
