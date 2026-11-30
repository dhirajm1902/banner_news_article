"""
Casey's - store locations scraper.

caseys.com sits behind Cloudflare (plain requests get 403). Its store finder
calls a GraphQL API:
    POST /api/graphql   GetStoresByFilters {latitude, longitude, limit}
which returns every store within roughly 15-20 miles of that point. We call it
for the points of a GRID_MILES grid laid over Casey's area (only points near a
known store), so every store is within reach of at least one grid point.

  Route 1 (free):  open caseys.com once in a real browser (patchright) to pass
                   Cloudflare, then call the API from inside the page (fetch).
  Route 2:         when Cloudflare doesn't clear (GitHub Actions' servers), the
                   same API calls go through the Zyte API (../zyte_fetch.py).

Completeness check: GetStoreStatisticsForState gives the site's own store
count per state. Any shortfall goes into df.attrs["failed_pages"], so the
location monitor flags removals for review instead of trusting them.
"""
import json
import math
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
from patchright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zyte_fetch import ZyteSession, zyte_available  # noqa: E402

SITE = "https://www.caseys.com"
url = SITE + "/locations/map"
API = SITE + "/api/graphql"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "caseys_locations.csv")
PROFILE_DIR = os.path.join(HERE, ".browser_profile_caseys")

GRID_MILES = 18     # grid spacing - every spot is <= 12.7 mi from a grid point
GRID_REACH = 50     # only grid points within this many miles of a known store
LIMIT = 300         # max stores per answer (an answer this full gets a warning)
BATCH = 8           # API calls in parallel

STATES = {
    "alabama": "AL", "arkansas": "AR", "florida": "FL", "illinois": "IL", "indiana": "IN",
    "iowa": "IA", "kansas": "KS", "kentucky": "KY", "michigan": "MI", "minnesota": "MN",
    "missouri": "MO", "nebraska": "NE", "north-dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "south-dakota": "SD", "tennessee": "TN", "texas": "TX", "wisconsin": "WI",
}
DAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]

# only the fields to_record() uses (no fuel prices / wait times - they change daily)
STORES_QUERY = """query GetStoresByFilters($input: StoresByCoordinateInput!) {
  storesByCoordinate(input: $input) { store {
    storeNumber shortName displayName brand
    address { line1 city stateAbbreviation postalCode phoneNumber }
    geoPoint { latitude longitude }
    amenities { key value isEnabled }
    amenityGroups { code amenities { displayName value { ... on BooleanAmenityValue { value } } } }
    storeOpenHours carryoutHours deliveryHours carwashHours locationUrl
    hours { type hours { dayOfWeek blocks { openTime { hour minute } closeTime { hour minute } } } }
  } } }"""
STATS_QUERY = """query GetStoreStatisticsForState($input: StoreStatisticsForStateInput!) {
  storeStatisticsForState(input: $input) { totalCount stateAbbreviation } }"""


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def stores_body(lat, lon):
    return {"operationName": "GetStoresByFilters", "query": STORES_QUERY,
            "variables": {"input": {"latitude": f"{lat:.5f}", "longitude": f"{lon:.5f}", "limit": LIMIT}}}


def stats_body(abbr):
    return {"operationName": "GetStoreStatisticsForState", "query": STATS_QUERY,
            "variables": {"input": {"stateAbbreviation": abbr}}}


# --------------------------------------------------------------------------- grid
def miles(a, b):
    """Great-circle distance in miles between (lat, lon) pairs."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 7918 * math.asin(math.sqrt(h))


def known_points():
    """Store coordinates from the last CSV - they decide where the grid goes."""
    if not os.path.exists(OUTPUT_CSV):
        return []
    df = pd.read_csv(OUTPUT_CSV, usecols=["Latitude", "Longitude"]).dropna()
    return list(zip(df["Latitude"], df["Longitude"]))


def grid_points(known):
    if known:
        lats, lons = [k[0] for k in known], [k[1] for k in known]
        lat0, lat1, lon0, lon1 = min(lats) - 1, max(lats) + 1, min(lons) - 1.3, max(lons) + 1.3
    else:  # no previous data: the whole Casey's region
        lat0, lat1, lon0, lon1 = 29.0, 49.5, -105.0, -80.0
    cells = {}
    for k in known:
        cells.setdefault((int(k[0] // 1), int(k[1] // 1)), []).append(k)

    def near_store(p):
        ci, cj = int(p[0] // 1), int(p[1] // 1)
        return any(miles(p, k) <= GRID_REACH for di in (-1, 0, 1) for dj in (-1, 0, 1)
                   for k in cells.get((ci + di, cj + dj), []))

    pts, lat = [], lat0
    while lat <= lat1:
        step = GRID_MILES / (69.0 * math.cos(math.radians(lat)))
        lon = lon0
        while lon <= lon1:
            if not known or near_store((lat, lon)):
                pts.append((lat, lon))
            lon += step
        lat += GRID_MILES / 69.0
    return pts


# --------------------------------------------------------------------------- transports
FETCH_JS = """async (bodies) => Promise.all(bodies.map(async (b) => {
    for (let attempt = 1; attempt <= 3; attempt++) {
        try {
            const r = await fetch('/api/graphql', {method: 'POST', credentials: 'include',
                headers: {'content-type': 'application/json', 'accept': 'application/json'},
                body: JSON.stringify(b)});
            if (r.ok) return await r.text();
        } catch (e) {}
        await new Promise(res => setTimeout(res, 1500 * attempt));
    }
    return null;
}))"""


def pass_cloudflare(page, wait_ms=45000):
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_function("document.title !== 'Just a moment...'", timeout=wait_ms)
    page.wait_for_timeout(2000)


def browser_caller(page):
    def call(bodies):
        return page.evaluate(FETCH_JS, bodies, isolated_context=False)
    return call


def zyte_caller(zyte):
    hdrs = {"accept": "application/json", "origin": SITE, "referer": url}

    def one(b):
        try:
            r = zyte.post(API, json_body=b, headers=hdrs)
            return r.text if r.ok else None
        except Exception:  # noqa: BLE001 - counted as a failed call
            return None

    def call(bodies):
        with ThreadPoolExecutor(len(bodies)) as pool:
            return list(pool.map(one, bodies))
    return call


# --------------------------------------------------------------------------- collection
def run_grid(call, points):
    stores, failed, full = {}, [], 0

    def take(batch, texts):
        nonlocal full
        bad = []
        for p, text in zip(batch, texts):
            try:
                found = json.loads(text)["data"]["storesByCoordinate"]
            except (TypeError, ValueError, KeyError):
                bad.append(p)
                continue
            full += len(found) >= LIMIT
            for x in found:
                stores[str(x["store"]["storeNumber"])] = x["store"]
        return bad

    for i in range(0, len(points), BATCH):
        batch = points[i:i + BATCH]
        failed += take(batch, call([stores_body(*p) for p in batch]))
        done = min(i + BATCH, len(points))
        if done % 200 < BATCH or done == len(points):
            print(f"  {done}/{len(points)} grid points - {len(stores)} stores ({len(failed)} failed)", flush=True)
    # failed calls are usually rate limiting: retry them slowly, one at a time
    for rnd in range(3):
        if not failed:
            break
        print(f"  retrying {len(failed)} failed grid points (round {rnd + 1})", flush=True)
        time.sleep(10 * (rnd + 1))
        retry, failed = failed, []
        for p in retry:
            failed += take([p], call([stores_body(*p)]))
            time.sleep(1)
    if full:
        print(f"  warning: {full} answers hit the {LIMIT}-store limit - raise LIMIT")
    return stores, len(failed)


def state_totals(call):
    totals, abbrs = {}, list(STATES.values())
    for i in range(0, len(abbrs), BATCH):
        part = abbrs[i:i + BATCH]
        for abbr, text in zip(part, call([stats_body(a) for a in part])):
            try:
                totals[abbr] = json.loads(text)["data"]["storeStatisticsForState"]["totalCount"]
            except (TypeError, ValueError, KeyError):
                pass
    return totals


def collect_with(call, points):
    stores, failed = run_grid(call, points)
    return stores, failed, state_totals(call)


def collect(points, interactive=False):
    """Browser route first; Zyte when Cloudflare does not clear."""
    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(PROFILE_DIR, headless=False, no_viewport=True)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                print("Opening locator (Cloudflare check)...")
                if interactive:
                    print("  (if a Cloudflare checkbox shows in the browser window, click it)")
                pass_cloudflare(page, 150000 if interactive else 45000)
                return collect_with(browser_caller(page), points)
            finally:
                context.close()
    except Exception as exc:  # noqa: BLE001
        if not zyte_available():
            raise
        print(f"Browser route failed ({type(exc).__name__}: {str(exc)[:100]}) - switching to the Zyte API")
        return collect_with(zyte_caller(ZyteSession()), points)


# --------------------------------------------------------------------------- parsing
def fmt_time(t):
    if not t:
        return ""
    h, m = t.get("hour", 0), t.get("minute", 0)
    return f"{(h % 12) or 12}:{m:02d}{'AM' if h < 12 else 'PM'}"


def format_hours(store, kind="STORE"):
    """Turn the structured hours list into 'Mon: 5:00AM-11:00PM; ...'."""
    for block in store.get("hours") or []:
        if (block.get("type") or "").upper() != kind:
            continue
        by_day = {}
        for day in block.get("hours") or []:
            spans = [f"{fmt_time(b.get('openTime'))}-{fmt_time(b.get('closeTime'))}"
                     for b in day.get("blocks") or []]
            by_day[(day.get("dayOfWeek") or "").upper()] = ", ".join(spans) or "Closed"
        if not by_day:
            return ""
        if len(set(by_day.values())) == 1:
            only = next(iter(by_day.values()))
            return "Open 24 Hours" if only in ("12:00AM-12:00AM", "12:00AM-11:59PM") else f"Mon-Sun: {only}"
        return "; ".join(f"{d[:3].title()}: {by_day.get(d, 'Closed')}" for d in DAYS)
    return ""


def text_hours(value):
    if isinstance(value, list):
        return "; ".join(str(v) for v in value if v)
    return str(value or "")


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else (phone or "")


def to_record(s):
    addr, geo = s.get("address") or {}, s.get("geoPoint") or {}
    amen = {a["key"]: a.get("isEnabled") for a in s.get("amenities") or []}
    amen_names = [a["value"] for a in s.get("amenities") or [] if a.get("isEnabled")]
    fuels = [a["displayName"] for g in s.get("amenityGroups") or [] if g.get("code") == "fuel"
             for a in g.get("amenities") or [] if (a.get("value") or {}).get("value")]
    other = [a["displayName"] for g in s.get("amenityGroups") or [] if g.get("code") != "fuel"
             for a in g.get("amenities") or [] if (a.get("value") or {}).get("value")]
    yn = lambda k: "Yes" if amen.get(k) else "No"  # noqa: E731
    page_url = s.get("locationUrl") or ""
    return {
        "Store Number": s.get("storeNumber"),
        "Store Name": s.get("displayName") or s.get("shortName"),
        "Brand": s.get("brand"),
        "Address": addr.get("line1"),
        "City": addr.get("city"),
        "State": addr.get("stateAbbreviation"),
        "Zip": addr.get("postalCode"),
        "Country": "US",
        "Phone": format_phone(addr.get("phoneNumber")),
        "Latitude": geo.get("latitude"),
        "Longitude": geo.get("longitude"),
        "Store Hours": format_hours(s, "STORE") or text_hours(s.get("storeOpenHours")),
        "Carryout Hours": text_hours(s.get("carryoutHours")),
        "Delivery Hours": text_hours(s.get("deliveryHours")),
        "Car Wash Hours": text_hours(s.get("carwashHours")),
        "24 Hours": yn("24hour"),
        "Pizza": yn("pizza"),
        "Pizza Delivery": yn("pizzadelivery"),
        "Car Wash": yn("carwash"),
        "Diesel": yn("diesel"),
        "Amenities": "; ".join(amen_names),
        "Fuel Types": "; ".join(fuels),
        "Other Services": "; ".join(other),
        "Store Page": (SITE + page_url) if page_url.startswith("/") else page_url,
    }


def scrape(interactive=False):
    """Return every location as a DataFrame (used by the location monitor)."""
    points = grid_points(known_points())
    print(f"{len(points)} grid points ({GRID_MILES}-mile grid)")
    stores, failed, totals = collect(points, interactive)

    df = pd.DataFrame([to_record(s) for s in stores.values()]).drop_duplicates(subset="Store Number")
    df = df.sort_values(["State", "City", "Store Number"]).reset_index(drop=True)

    # compare with the site's own per-state counts
    have = df["State"].value_counts().to_dict() if not df.empty else {}
    short = {s: (n, have.get(s, 0)) for s, n in totals.items() if have.get(s, 0) < n}
    print(f"Found {len(df)} stores; site's own count {sum(totals.values()) or '?'}; "
          f"{failed} API calls failed")
    for s, (n, h) in sorted(short.items()):
        print(f"  {s}: found {h} of {n}")
    missing = sum(n - h for n, h in short.values())
    df.attrs["failed_pages"] = failed + missing  # > 0 -> monitor flags removals for review
    return df


def main():
    start = time.time()
    df = scrape(interactive=True)
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"\nScraped {len(df)} stores -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["State"].value_counts().to_string())
    print(df[["Store Number", "Store Name", "City", "State", "Phone", "Store Hours"]].head(10).to_string())


if __name__ == "__main__":
    main()
