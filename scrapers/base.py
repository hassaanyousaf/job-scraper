"""
BaseScraper: shared HTTP + storage plumbing for every portal scraper.

Storage model (no database): each scraper owns one JSON file under data/.
The file looks like:

    {
      "portal": "freelancer",
      "last_run": "2026-12-31T10:00:00+00:00",
      "job_count": 123,
      "jobs": [ <normalized job>, ... ]   # newest first, de-duplicated
    }

Re-running merges: existing jobs are kept, new ones are added, and any job that
reappears is refreshed. De-duplication is by (portal, external_id).
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import config


class BaseScraper:
    #: short portal key, e.g. "freelancer". Set by subclasses.
    name: str = "base"

    def __init__(self) -> None:
        self._last_request_ts = 0.0
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": config.USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        })
        # route every request through the configured proxy, when set.
        # Some portals (e.g. CrowdWorks) need the rotating endpoint because the
        # sticky IP is blocked — config.proxies_for() picks the right one.
        proxies = config.proxies_for(self.name)
        if proxies:
            self.session.proxies.update(proxies)

    # ------------------------------------------------------------------ HTTP
    def _request(self, url: str, params=None, headers=None) -> requests.Response:
        last_err: Exception | None = None
        for attempt in range(1, config.MAX_RETRIES + 1):
            self._respect_rate_limit()
            try:
                resp = self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=config.REQUEST_TIMEOUT,
                )
                resp.raise_for_status()
                # requests falls back to ISO-8859-1 when no charset header is
                # sent; most sites are UTF-8, so correct that to avoid mojibake.
                if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                    resp.encoding = resp.apparent_encoding or "utf-8"
                return resp
            except Exception as err:  # noqa: BLE001 - retry on anything
                last_err = err
                wait = config.RETRY_BACKOFF * attempt
                print(f"  [{self.name}] request failed (attempt {attempt}/"
                      f"{config.MAX_RETRIES}): {err} -> retrying in {wait:.0f}s")
                time.sleep(wait)
        raise RuntimeError(f"[{self.name}] giving up on {url}: {last_err}")

    def get_json(self, url: str, params=None, headers=None) -> dict:
        return self._request(url, params=params, headers=headers).json()

    def get_text(self, url: str, params=None, headers=None) -> str:
        return self._request(url, params=params, headers=headers).text

    def _respect_rate_limit(self) -> None:
        elapsed = time.time() - self._last_request_ts
        if elapsed < config.RATE_LIMIT_SECONDS:
            time.sleep(config.RATE_LIMIT_SECONDS - elapsed)
        self._last_request_ts = time.time()

    # --------------------------------------------------------------- Scrape
    def fetch_new(self, max_jobs: int = config.DEFAULT_MAX_JOBS) -> list[dict]:
        """Return a list of normalized job dicts. Implemented by subclasses."""
        raise NotImplementedError

    # -------------------------------------------------------------- Storage
    @property
    def output_path(self) -> Path:
        return config.DATA_DIR / f"{self.name}.json"

    def existing_ids(self) -> set[str]:
        """external_ids already stored — lets a scraper skip re-enriching them."""
        return {j["external_id"] for j in self._load_existing().get("jobs", [])}

    def _load_existing(self) -> dict:
        if self.output_path.exists():
            try:
                return json.loads(self.output_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        return {"portal": self.name, "last_run": None, "job_count": 0, "jobs": []}

    def save(self, jobs: list[dict]) -> dict:
        """Merge new jobs into the portal's JSON file (dedupe by external_id)."""
        store = self._load_existing()
        by_id: dict[str, dict] = {j["external_id"]: j for j in store.get("jobs", [])}

        added = 0
        for job in jobs:
            ext = job["external_id"]
            if ext not in by_id:
                added += 1
            by_id[ext] = job  # add or refresh

        merged = list(by_id.values())
        merged.sort(key=lambda j: j.get("posted_at") or "", reverse=True)

        store.update(
            portal=self.name,
            last_run=datetime.now(timezone.utc).isoformat(),
            job_count=len(merged),
            jobs=merged,
        )
        self.output_path.write_text(
            json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return {"added": added, "total": len(merged), "path": str(self.output_path)}

    # ------------------------------------------------------------- Helpers
    @staticmethod
    def _ts_to_iso(epoch: int | float | None) -> str | None:
        if not epoch:
            return None
        return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()
