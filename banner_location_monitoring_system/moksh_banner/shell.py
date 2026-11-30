"""
Shell (US) - station locations scraper.

The shell.us station locator embeds Shell's "geoapp" locator, which reads a
public JSON API (no key, no bot wall):

    https://shellgsllocator.geoapp.me/api/v2/locations/within_bounds
        ?sw[]=<lat>&sw[]=<lng>&ne[]=<lat>&ne[]=<lng>&locale=en_US&format=json

For a small box it returns the stations in it ("locations"); for a big box it
returns only map "clusters". So we start with boxes over the US (lower 48,
Alaska, Hawaii, Puerto Rico) and keep splitting any box that comes back with
clusters into 4 smaller boxes until every box returns plain stations.

Each station has id, name, address, phone, lat/lng, brand, site category and
an amenity code list (fuels, shop, car wash, EV, truck services ...).
Box responses are cached in shell_cache.json so a re-run resumes.
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

SITE = "https://www.shell.us"
url = SITE + "/shell-stations/station-locator.html"
API = "https://shellgsllocator.geoapp.me/api/v2/locations/within_bounds"
DETAIL_API = "https://shellgsllocator.geoapp.me/api/v2/locations/{}"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "shell_locations.csv")
CACHE_FILE = os.path.join(HERE, "shell_cache.json")
DETAIL_CACHE = os.path.join(HERE, "shell_details_cache.json")

# (south, west, north, east)
REGIONS = {
    "Lower 48": (24.0, -125.0, 49.5, -66.5),
    "Alaska": (51.0, -180.0, 71.5, -129.5),
    "Hawaii": (18.5, -161.0, 22.5, -154.5),
    "Puerto Rico / USVI": (17.5, -68.0, 18.7, -64.4),
}
KEEP_COUNTRIES = {"US", "PR", "VI"}
MAX_DEPTH = 14
WORKERS = 8
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": url,
}
STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
    "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR",
    "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD",
    "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA",
    "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
    "Puerto Rico": "PR", "Virgin Islands": "VI",
}

_local = threading.local()
_lock = threading.Lock()


def session():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(HEADERS)
    return _local.s


def box_key(box):
    return ",".join(f"{v:.5f}" for v in box)


def query(box, cache, tries=4):
    key = box_key(box)
    if key in cache:
        return cache[key]
    s, w, n, e = box
    params = {"sw[]": [s, w], "ne[]": [n, e], "locale": "en_US", "format": "json"}
    for attempt in range(tries):
        try:
            r = session().get(API, params=params, timeout=60)
            if r.status_code == 200:
                data = r.json()
                result = {"locations": data.get("locations") or [],
                          "clusters": len(data.get("clusters") or [])}
                with _lock:
                    cache[key] = result
                return result
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"failed box {key}")


def split(box):
    s, w, n, e = box
    mlat, mlng = (s + n) / 2, (w + e) / 2
    return [(s, w, mlat, mlng), (s, mlng, mlat, e), (mlat, w, n, mlng), (mlat, mlng, n, e)]


# --------------------------------------------------------------------------- crawl
def load_cache():
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_cache(cache):
    tmp = CACHE_FILE + ".tmp"
    with _lock, open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f)
    os.replace(tmp, CACHE_FILE)


def crawl(cache):
    stations = {}
    for name, region in REGIONS.items():
        level, depth = [region], 0
        while level:
            with ThreadPoolExecutor(WORKERS) as pool:
                results = list(pool.map(lambda b: query(b, cache), level))
            nxt = []
            for box, res in zip(level, results):
                for loc in res["locations"]:
                    stations[str(loc["id"])] = loc
                if res["clusters"]:
                    if depth >= MAX_DEPTH:
                        print(f"  ! box {box_key(box)} still clustered at max depth")
                    else:
                        nxt += split(box)
            save_cache(cache)
            print(f"  {name}: depth {depth}, {len(level)} boxes -> {len(stations)} stations so far")
            level, depth = nxt, depth + 1
    return stations


# --------------------------------------------------------------------------- details
def load_details():
    if os.path.exists(DETAIL_CACHE):
        with open(DETAIL_CACHE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_details(details):
    tmp = DETAIL_CACHE + ".tmp"
    with _lock, open(tmp, "w", encoding="utf-8") as f:
        json.dump(details, f)
    os.replace(tmp, DETAIL_CACHE)


def fetch_detail(sid, tries=4):
    for attempt in range(tries):
        try:
            r = session().get(DETAIL_API.format(sid), params={"locale": "en_US", "format": "json"}, timeout=60)
            if r.status_code == 200:
                d = r.json()
                return {k: d.get(k) for k in ("fuels", "opening_hours", "shop_opening_hours",
                                              "carwash_opening_hours", "ev_charging")}
            if r.status_code == 404:
                return {}
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"failed detail {sid}")


def collect_details(ids, details):
    todo = [i for i in ids if i not in details]
    print(f"\nDetails: {len(ids)} stations, {len(ids) - len(todo)} cached, {len(todo)} to fetch")
    failed = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(fetch_detail, i): i for i in todo}
        for n, fut in enumerate(as_completed(futures), 1):
            try:
                details[futures[fut]] = fut.result()
            except Exception:  # noqa: BLE001
                failed += 1
            if n % 500 == 0 or n == len(todo):
                save_details(details)
                print(f"  {n}/{len(todo)} fetched ({failed} failed)")
    if failed:
        print(f"{failed} details failed - run again to retry them")
    return details


# --------------------------------------------------------------------------- output
FUEL_NAMES = {
    "low_octane_gasoline": "Regular", "midgrade_gasoline": "Midgrade", "premium_gasoline": "Premium",
    "shell_regular_diesel": "Diesel", "truck_only_diesel": "Truck Diesel",
    "e85": "E85", "e15": "E15", "biodiesel": "Biodiesel", "renewable_diesel": "Renewable Diesel",
    "auto_rv_propane": "Propane", "kerosene": "Kerosene", "cng": "CNG", "lng": "LNG",
    "hydrogen": "Hydrogen", "adblue_pump": "DEF at Pump",
}
DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def pretty(code):
    return code.replace("_", " ").strip().title()


def fmt_time(t):
    h, m = (int(x) for x in t.split(":")[:2])
    return f"{(h % 12) or 12}:{m:02d}{'AM' if h < 12 else 'PM'}"


def format_hours(spec):
    """[{'days': ['Mon', 'Fri'], 'hours': [['06:00', '22:00']]}, ...] -> text.
    'days' is a [first, last] range."""
    if not spec:
        return ""
    parts = []
    for block in spec:
        days = block.get("days") or []
        spans = block.get("hours") or []
        text = ", ".join("Open 24 Hours" if a == "00:00" and b in ("23:59", "24:00", "00:00")
                         else f"{fmt_time(a)}-{fmt_time(b)}" for a, b in spans) or "Closed"
        label = days[0] if len(days) == 1 or days[0] == days[-1] else f"{days[0]}-{days[-1]}"
        parts.append((label, text))
    if len(parts) == 1 and parts[0][0] in ("Mon-Sun",) and parts[0][1] == "Open 24 Hours":
        return "Open 24 Hours"
    return "; ".join(f"{d}: {t}" for d, t in parts)


def to_record(loc, detail):
    amen = loc.get("amenities") or []
    amen_set = set(amen)
    detail = detail or {}
    fuels = [FUEL_NAMES.get(f, pretty(f)) for f in detail.get("fuels") or []]
    hours = format_hours(detail.get("opening_hours"))
    yn = lambda cond: "Yes" if cond else "No"  # noqa: E731
    state = loc.get("state") or ""
    return {
        "Store Number": loc.get("id"),
        "Store Name": loc.get("name"),
        "Brand": loc.get("brand"),
        "Site Category": loc.get("mdm_site_category"),
        "Operator": loc.get("operator_name"),
        "Address": loc.get("address"),
        "City": (loc.get("city") or "").title(),
        "State": STATES.get(state, state) or (loc.get("country_code") if loc.get("country_code") in ("PR", "VI") else ""),
        "Zip": loc.get("postcode"),
        "Country": loc.get("country_code"),
        "Phone": loc.get("telephone"),
        "Latitude": loc.get("lat"),
        "Longitude": loc.get("lng"),
        "Inactive": yn(loc.get("inactive")),
        "Store Hours": hours,
        "Shop Hours": format_hours(detail.get("shop_opening_hours")),
        "Car Wash Hours": format_hours(detail.get("carwash_opening_hours")),
        "24 Hours": yn("twenty_four_hour" in amen_set or hours == "Open 24 Hours"),
        "Shop": yn("shop" in amen_set),
        "Car Wash": yn("carwash" in amen_set or bool(detail.get("carwash_opening_hours"))),
        "EV Charging": yn("with EV" in (loc.get("mdm_site_category") or "") or bool(detail.get("ev_charging"))),
        "Diesel": yn(any("diesel" in f for f in detail.get("fuels") or [])),
        "Truck Friendly": yn(any(a.startswith("hgv") or "truck" in a or "high_speed_diesel" in a for a in amen)),
        "Fuel Types": "; ".join(fuels),
        "Amenities": "; ".join(pretty(a) for a in amen),
        "Store Page": loc.get("website_url"),
    }


def scrape(use_cache=False):
    """Return every location as a DataFrame (used by the location monitor).
    The monitor uses use_cache=False: the map-box cache holds the station list
    itself, so a cached run would never see new or closed stations."""
    stations = crawl(load_cache() if use_cache else {})

    keep = [s for s in stations.values() if (s.get("country_code") or "") in KEEP_COUNTRIES]
    details = collect_details(sorted(str(s["id"]) for s in keep), load_details() if use_cache else {})
    df = pd.DataFrame([to_record(s, details.get(str(s["id"]))) for s in keep])
    df = df.drop_duplicates(subset="Store Number")
    df = df.sort_values(["State", "City", "Store Number"]).reset_index(drop=True)
    df.attrs["found_total"] = len(stations)
    return df


def main():
    start = time.time()
    df = scrape(use_cache=True)
    stations = range(df.attrs["found_total"])
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} US stations ({len(stations)} found in total incl. "
          f"Canada/Mexico border boxes) -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["Brand"].value_counts().head(10).to_string())
    print(df["State"].value_counts().head(15).to_string())


if __name__ == "__main__":
    main()
