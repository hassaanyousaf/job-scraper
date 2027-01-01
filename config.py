"""
Central configuration for the Job Scraper.

No database: every portal writes its results to a JSON file under data/.
Everything tunable (tech filters, rate limits, output location) lives here.
"""
import os
import re
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# .env loader (tiny, dependency-free). Keeps secrets out of source.
# ---------------------------------------------------------------------------
def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv(PROJECT_ROOT / ".env")
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = 45          # seconds (proxy adds latency)
RATE_LIMIT_SECONDS = 1.0      # pause between requests to the same portal
MAX_RETRIES = 3
RETRY_BACKOFF = 2.0           # seconds, multiplied by attempt number

# ---------------------------------------------------------------------------
# Proxy — every scraper request is routed through PROXY_URL when set.
# Configured via .env (PROXY_URL=http://USER:PASS@HOST:PORT). DataImpulse sticky
# (port 10001+ holds one IP for the session).
#
# Some sites reputation/geo-block whatever sticky IP we hold (CrowdWorks, a
# Japan-domestic site with tight anti-bot, 403s the sticky IP). For those we
# route through the ROTATING endpoint (port 10000 gives a fresh IP per request),
# which sidesteps a single flagged IP. PROXY_ROTATING_PORT is derived from the
# sticky URL by swapping the port; override via .env if your plan differs.
# ---------------------------------------------------------------------------
PROXY_URL = os.getenv("PROXY_URL") or None
PROXIES = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else None

PROXY_ROTATING_PORT = os.getenv("PROXY_ROTATING_PORT", "10000").strip()


def _swap_proxy_port(url: str | None, port: str) -> str | None:
    if not url:
        return None
    return re.sub(r"(@[^:/]+):\d+", rf"\1:{port}", url)


# Rotating variant of the proxy (fresh IP per request).
PROXY_URL_ROTATING = os.getenv("PROXY_URL_ROTATING") or _swap_proxy_port(
    PROXY_URL, PROXY_ROTATING_PORT
)

# Portals whose exit IP must rotate (the sticky IP is blocked by the site).
PORTALS_NEED_ROTATING_PROXY = {"crowdworks"}


def proxies_for(portal: str | None = None) -> dict | None:
    """The proxies dict to use for a given portal: rotating for sites that need
    it, otherwise the sticky proxy. None when no proxy is configured."""
    if not PROXY_URL:
        return None
    if portal in PORTALS_NEED_ROTATING_PROXY and PROXY_URL_ROTATING:
        return {"http": PROXY_URL_ROTATING, "https": PROXY_URL_ROTATING}
    return {"http": PROXY_URL, "https": PROXY_URL}


def masked_proxy(url: str | None = PROXY_URL) -> str | None:
    """Proxy URL with credentials hidden, safe for logs."""
    if not url:
        return None
    return re.sub(r"//[^@]+@", "//***:***@", url)

# ---------------------------------------------------------------------------
# Freelancer.com
# ---------------------------------------------------------------------------
FREELANCER_API = "https://www.freelancer.com/api/projects/0.1/projects/active/"

# Tech categories (used to tag / double-check results client-side)
#   1   = Websites, IT & Software
#   104 = Artificial Intelligence
#   9   = Mobile Phones & Computing
#   5   = Engineering & Science
FREELANCER_TECH_CATEGORY_IDS = {1, 104, 9, 5}

# Curated tech skill IDs matching the Upwork target set
# (Web/Mobile/Software Dev, DevOps & Solution Architecture, Database Mgmt,
#  Data Science & Analytics, ERP/CRM). Used as the server-side jobs[] filter.
FREELANCER_TECH_SKILL_IDS = [
    3,     # PHP
    7,     # Java
    9,     # JavaScript
    13,    # Python
    15,    # .NET
    17,    # Website Design
    44,    # Mobile App Development
    58,    # iPhone
    59,    # Android
    68,    # SQL
    69,    # WordPress
    106,   # C# Programming
    113,   # Django
    116,   # Software Architecture
    147,   # CRM
    272,   # ERP
    292,   # Machine Learning (ML)
    305,   # MySQL
    335,   # HTML
    500,   # Node.js
    607,   # PostgreSQL
    669,   # Laravel
    709,   # Database Development
    759,   # React.js
    761,   # Data Science
    1002,  # Docker
    1039,  # Data Analytics
    1088,  # Full Stack Development
    1541,  # Kubernetes
    1678,  # DevOps
]

# API selectors — ask for everything client-related so that if the feed ever
# (or when run authenticated) exposes owner data, we capture it automatically.
FREELANCER_SELECTORS = {
    "full_description": "true",
    "job_details": "true",
    "user_details": "true",
    "user_country_details": "true",
    "user_reputation": "true",
    "user_employer_reputation": "true",
    "user_status": "true",
    "user_location_details": "true",
    "user_profile_description": "true",
    "user_display_info": "true",
    "sort_field": "time_updated",
}

# How much to pull per run
DEFAULT_PAGE_SIZE = 50        # Freelancer caps list pages around this
DEFAULT_MAX_JOBS = 100        # safety cap per run for the slice

# ---------------------------------------------------------------------------
# Workana
# ---------------------------------------------------------------------------
# JS SPA, but the listing is backed by a JSON endpoint that responds when the
# request carries an XHR header. Category it-programming = tech.
WORKANA_JOBS_URL = "https://www.workana.com/en/jobs"
WORKANA_CATEGORY = "it-programming"
WORKANA_XHR_HEADERS = {
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

# ---------------------------------------------------------------------------
# Dice.com  (tech JOB BOARD — hiring companies / recruiters, not freelance)
# ---------------------------------------------------------------------------
# Server-rendered Next.js: job data lives in the __NEXT_DATA__ JSON blob.
DICE_JOBS_URL = "https://www.dice.com/jobs"
DICE_QUERY = "software engineer"      # broad tech query
DICE_PAGE_SIZE = 20

# ---------------------------------------------------------------------------
# PeoplePerHour  (freelance marketplace)
# ---------------------------------------------------------------------------
# Server-rendered HTML; job cards parsed from the listing page.
PPH_JOBS_URL = "https://www.peopleperhour.com/freelance-jobs/technology-programming"

# ---------------------------------------------------------------------------
# CrowdWorks  (crowdworks.jp — Japan-domestic freelance marketplace, Japanese)
# ---------------------------------------------------------------------------
# Vue SPA; search state JSON is embedded in <div id="vue-container" data="...">.
CROWDWORKS_JOBS_URL = "https://crowdworks.jp/public/jobs/group/development"

# ---------------------------------------------------------------------------
# freelancermap  (freelancermap.com — IT/tech freelance & contractor projects)
# ---------------------------------------------------------------------------
# Server-rendered HTML. The tech category listing shows the ~22 newest projects
# logged out (pagination is ignored without an account). Each card exposes the
# CLIENT COMPANY NAME, location, type and posting time; the detail page carries
# a full schema.org JobPosting JSON-LD (title, full description, ISO datePosted,
# validThrough, hiringOrganization name, jobLocation, numeric id). No client
# email is exposed by the platform — any website/email is mined from the
# description text, same as the other portals.
FREELANCERMAP_BASE = "https://www.freelancermap.com"
# Tech categories to search (Upwork-equivalent). web-and-software-development is
# the core match; add more category slugs here to widen the net.
FREELANCERMAP_CATEGORIES = ["web-and-software-development"]

# ---------------------------------------------------------------------------
# Scheduler (24/7 loop)
# ---------------------------------------------------------------------------
# Round-robin: hit ONE portal, wait SCHEDULE_STAGGER_SECONDS, hit the next, and so
# on. After every portal has been hit once (a full rotation), sleep
# SCHEDULE_ROTATION_PAUSE_SECONDS before starting the next rotation. With the
# defaults below (6 portals, 10s stagger, 600s pause) each portal is refreshed
# about once every ~11 minutes.
SCHEDULE_STAGGER_SECONDS = int(os.getenv("SCHEDULE_STAGGER_SECONDS", "10"))   # seconds between consecutive portal requests
SCHEDULE_ROTATION_PAUSE_SECONDS = int(os.getenv("SCHEDULE_ROTATION_PAUSE_SECONDS", "600"))  # seconds to rest after a full rotation (0 = continuous)
SCHEDULE_HEARTBEAT_SECONDS = int(os.getenv("SCHEDULE_HEARTBEAT_SECONDS", "30"))  # how often to log an "alive" heartbeat during the rotation pause (0 = off)
SCHEDULE_MAX_JOBS_PER_CYCLE = 50      # newest N per portal each hit (dedup handles the rest)
SCHEDULE_ERROR_BACKOFF = 30           # seconds to wait after an unexpected error

# When true, launching the backend (uvicorn) also starts the scraper loop in a
# background thread, so ONE command runs everything. Set SCRAPER_AUTOSTART=0 in
# .env to run the API alone (e.g. while developing the frontend).
SCRAPER_AUTOSTART = os.getenv("SCRAPER_AUTOSTART", "1").strip() not in ("0", "false", "False", "")

# ---------------------------------------------------------------------------
# Backend API
# ---------------------------------------------------------------------------
BACKEND_LOG_FILE = LOG_DIR / "backend.log"
API_DEFAULT_PAGE_SIZE = 50
API_MAX_PAGE_SIZE = 500
