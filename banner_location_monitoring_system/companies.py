"""
companies.py - registry of team members and the companies they monitor.

Each team member has a folder <analyst>_banner/ holding
  - their scraper modules (each with `scrape() -> pandas.DataFrame`)
  - banners.py with a COMPANIES list describing those scrapers
The folder decides who owns a company: everything in komal_banner/ is Komal's.
Members only ever edit their own folder, so nobody's changes collide.

The registry is synced into blms_analysts / blms_companies on every run.
Switch a company off by setting is_active = false in Supabase (the monitor
skips it). Team emails are kept only in Supabase (blms_analysts.email), never
in this repo.

Company fields (banners.py)
  key              stable identifier (never rename - used as the DB key);
                   must be unique across ALL members
  company_name, website_url, locator_url, scraper_type   shown on the dashboard
  module           scraper file name in the folder, without .py
  id_field         scraper column holding the official store ID, or None.
                   The store-page URL is used where a site has no numeric ID
                   (the slug is stable per store).
  min_locations    a scrape returning fewer rows than this is treated as
                   incomplete (blocked / layout change) and nothing is removed.
  needs_browser    True = patchright + a display (xvfb-run in CI).
  country          default country when the scraper has none (default US)
  run_day          weekday this company is scraped: mon, tue, wed, thu, fri,
                   sat or sun. Spread heavy scrapers over different days so no
                   single run is long or hammers one network. Left out, a fixed
                   day is picked automatically from the key. A failed or
                   incomplete scrape is retried on the next 2 days.

To add a company: drop a scraper with a scrape() function into your folder
and add one entry to your banners.py.
To add a team member: add them to ANALYSTS and create <key>_banner/banners.py.
"""
import importlib.util
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent

# analyst key (= folder prefix) -> display name
ANALYSTS = {
    "surya": "Surya",
    "komal": "Komal",
    "dhiraj": "Dhiraj",
    "shuvechha": "Shuvechha",
    "bhavesh": "Bhavesh",
    "moksh": "Moksh",
}


# weekday names in Python's date.weekday() order (Monday = 0)
RUN_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def analyst_dir(analyst: str) -> Path:
    return HERE / f"{analyst}_banner"


def _load_banners(analyst: str) -> list[dict]:
    path = analyst_dir(analyst) / "banners.py"
    if not path.exists():
        return []
    spec = importlib.util.spec_from_file_location(f"banners_{analyst}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = []
    for c in getattr(mod, "COMPANIES", []):
        day = str(c.get("run_day") or RUN_DAYS[zlib.crc32(c["key"].encode()) % 7]).lower()[:3]
        if day not in RUN_DAYS:
            raise ValueError(f"{analyst}_banner: '{c['key']}' has run_day '{c.get('run_day')}' - "
                             f"use one of {', '.join(RUN_DAYS)}")
        out.append({**c, "analyst": analyst, "run_day": day})
    return out


def _load_all() -> list[dict]:
    out, seen = [], {}
    for analyst in ANALYSTS:
        for c in _load_banners(analyst):
            if c["key"] in seen:
                raise ValueError(f"Company key '{c['key']}' is used by both "
                                 f"{seen[c['key']]} and {analyst} - keys must be unique")
            seen[c["key"]] = analyst
            out.append(c)
    return out


COMPANIES = _load_all()

# Default monitoring cadence written to blms_companies.scrape_frequency.
DEFAULT_FREQUENCY = "weekly"
