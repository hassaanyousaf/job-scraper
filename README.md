# Multi-Portal Job Scraper

Collects tech/software job postings from freelance portals and stores them as
JSON files (no database). The goal is **client/lead data** — above all a client
website or email — plus full job data.

Currently implemented: **Freelancer, Workana, Dice, PeoplePerHour, CrowdWorks, freelancermap**.
(Built In is blocked by a targeted Cloudflare rule and is not scrapable without a
paid proxy/captcha-solver — deprioritized.)

## Requirements

- Python 3.10+
- Install dependencies into a virtual environment:

```bash
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

- Configure secrets: copy `.env.example` to `.env` and set `PROXY_URL`. All
  scraper requests are routed through this proxy (a DataImpulse sticky proxy).
  Leave `PROXY_URL` unset to go direct. `.env` is gitignored — never commit it.

## Usage

```bash
.venv\Scripts\python run.py                    # run all portals
.venv\Scripts\python run.py --portal workana   # run one portal
.venv\Scripts\python run.py --max-jobs 50      # cap jobs pulled per portal
```

Portals: `freelancer`, `workana`, `dice`, `peopleperhour`, `crowdworks`, `freelancermap`.

Results are written to `data/<portal>.json`. Re-running merges new jobs into the
same file and de-duplicates by `external_id`, so it is safe to run on a schedule
(e.g. every 10 minutes) to accumulate newly-posted jobs.

## Layout

```
config.py                 # tech filters, selectors, rate limits, paths
run.py                    # CLI entry point
scrapers/
  base.py                 # BaseScraper: HTTP (retry/rate-limit) + JSON storage
  freelancer.py           # Freelancer.com   (public JSON API)
  workana.py              # Workana          (JSON via XHR header)
  dice.py                 # Dice.com         (HTML cards + detail-page enrich)
  peopleperhour.py        # PeoplePerHour    (HTML listing cards)
  crowdworks.py           # CrowdWorks (JP)  (embedded JSON + employer enrich)
  freelancermap.py        # freelancermap    (HTML cards + JobPosting JSON-LD)
utils/
  client_extract.py       # mine description text for website/email/handles
backend/
  main.py                 # FastAPI app (routes, logging, request middleware)
  store.py                # read-only loader over data/*.json (mtime cache)
run_scheduler.py          # 24/7 scrape loop
data/
  <portal>.json           # output per portal (generated)
logs/
  backend.log             # API logs (generated)
```

## Per-portal access + client data

| Portal | Type | Access | Key client data captured |
|---|---|---|---|
| Freelancer | marketplace | public JSON API | billing country, reputation flags; website from description |
| Workana | marketplace | JSON (XHR header) | author initials, country, rating, isCompany; website from description |
| Dice | job board | HTML cards + detail | company name, company-profile URL, salary, location; website from description |
| PeoplePerHour | marketplace | HTML listing | buyer name, buyer profile URL, budget, proposals; website from description |
| CrowdWorks | marketplace (JP) | embedded JSON + employer profile | company name, prefecture, post history, verification, **company website** |
| freelancermap | marketplace (IT, EU) | HTML cards + detail JobPosting JSON-LD | **client company name**, location, type, **ISO post date**, validity; website from description |

> No portal exposes a client email as a structured field. The reliable lead
> source is self-disclosed websites/emails in the job (or, for CrowdWorks, the
> employer profile free-text), extracted by `utils/client_extract.py`.

## What each stored job contains

Normalized fields (`portal`, `external_id`, `url`, `title`, `description`,
`posted_at`, `type`, `budget_min/max`, `currency`, `skills`, `categories`,
`bid_count`, ...), a `client` block with every client signal available plus
anything mined from the description (`websites_in_text`, `emails_in_text`,
`handles_in_text`), and the complete original API payload under `raw`.

## Running everything — ONE command

Starting the backend also starts the scraper. The API and the 24/7 scrape loop
run together in a single process:

```bash
.venv\Scripts\uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

On startup the backend launches the scraper in a background thread; the API
serves what it collects. Press **Ctrl+C** to stop both. Check it's running at
`http://localhost:8000/scraper`.

To run the **API alone** (no scraping — e.g. while building the frontend), set
`SCRAPER_AUTOSTART=0` in `.env`. Use a single worker (the default); multiple
workers would start multiple scrape loops writing the same files.

### The scraper loop (round-robin)

Hits one portal, waits `SCHEDULE_STAGGER_SECONDS` (default 10), hits the next,
and cycles through all portals. After a full rotation (every portal hit once) it
rests `SCHEDULE_ROTATION_PAUSE_SECONDS` (default 600 = 10 min) before the next
rotation. With 6 portals, a 10s stagger and a 600s pause, each portal is
refreshed about once every ~11 min. Set the pause to `0` to rotate continuously.
Both are overridable in `.env`. Every request goes through the proxy in `.env`.
An error on one portal is logged and the rotation continues.

Each hit: pull the newest N jobs for that portal → de-dup into `data/<portal>.json`.
Any website or email disclosed inside a job is captured by the scrapers and
stored in the job's `client` block (`websites_in_text` / `emails_in_text`).

**To survive reboots (true 24/7):** run the uvicorn command as a background
service, e.g. Windows Task Scheduler ("At startup", restart on failure) or a
service wrapper like NSSM.

### Running the scraper standalone (optional)

If you ever want the scrape loop *without* the API:

```bash
.venv\Scripts\python run_scheduler.py               # round-robin, forever
.venv\Scripts\python run_scheduler.py --stagger 10  # seconds between portals
.venv\Scripts\python run_scheduler.py --pause 600   # seconds to rest after each rotation
.venv\Scripts\python run_scheduler.py --once        # one full rotation then exit
```

## Backend API

A FastAPI service over the `data/<portal>.json` files. It serves the data and
(by default) runs the scraper in the background. It re-reads a file when its
mtime changes, so it always serves fresh data as the scraper writes.

Logs go to the console **and** `logs/backend.log` (startup summary + one line per
request with method, path, status, timing). Interactive docs: `http://localhost:8000/docs`.

Endpoints:

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | status + counts + whether the scraper is running |
| GET | `/scraper` | background scraper status (running, stagger, proxy) |
| GET | `/portals` | per-portal job counts + last run |
| GET | `/stats` | totals, jobs with website/email, leads, per-portal breakdown |
| GET | `/jobs` | list/filter jobs (`portal`, `q`, `skill`, `category`, `has_website`, `has_email`, `limit`, `offset`, `include_raw`) |
| GET | `/jobs/{portal}/{external_id}` | one job (full payload) |
| GET | `/leads` | contact-bearing jobs only, flattened (`portal`, `has_email`) |
| GET | `/export/jobs.json` | export jobs as JSON |
| GET | `/export/leads.csv` | export leads as CSV |

## Notes on client data (important)

Freelancer anonymizes the project owner when not authenticated: no name,
website or email is exposed as a field (the "Email verified" badge is only a
flag, never the address). The reliable lead source is therefore **self-disclosed
websites/emails inside the job** — which `utils/client_extract.py` pulls out and
stores in `client.websites_in_text` / `client.emails_in_text`. In testing, ~13%
of tech jobs disclosed a real client website. Whatever a job reveals (a website,
a link, or an email) is captured and stored as-is; the project does not crawl
external sites.

## Roadmap

- [x] Freelancer.com scraper → JSON
- [x] Workana, Dice, PeoplePerHour, CrowdWorks scrapers
- [x] 24/7 incremental scheduler (10-min cycles, de-dup, auto-recovers from errors)
- [x] FastAPI backend (jobs + leads, filtering, JSON/CSV export, request logging)
- [ ] Dashboard (frontend UI)
- [ ] Built In (needs paid proxy/solver — on hold)
```
