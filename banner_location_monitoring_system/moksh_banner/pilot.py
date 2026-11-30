"""
Pilot Flying J (Pilot, Flying J, ONE9, Mr. Fuel ...) - locations scraper.

pilotcompany.com (SvelteKit) has two public JSON endpoints, no bot wall:

    /api/locations/radiusSearch?latitude=..&longitude=..&radius=..
        every location within the radius (radius is capped at 500 miles,
        no cap on the number of results). Each location carries its lines of
        business (travel center brand, restaurants, service center) with
        phone, lat/lng, hours, 24h flag, open date, plus fuel types.
    /api/locations/<locationId>
        the same record, but its "offerings" also carry names
        (ATM, Showers, Truck Parking Spaces + quantity, square footage, ...).

(/api/locations/ on its own is not a list - it returns 404.)

Step 1 sweeps the US + Canada with overlapping 500-mile radius searches.
Step 2 fetches each location's detail record for the named amenities.
Detail records are cached in pilot_cache.json so a re-run resumes.
"""
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

SITE = "https://pilotcompany.com"
url = SITE + "/locations/search"
RADIUS_API = SITE + "/api/locations/radiusSearch"
DETAIL_API = SITE + "/api/locations/{}"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "pilot_locations.csv")
CACHE_FILE = os.path.join(HERE, "pilot_cache.json")

RADIUS = 500                    # miles - the API maximum
STEP_MILES = 400                # grid spacing (< 500*sqrt(2), so circles overlap)
LAT_RANGE = (24.0, 64.0)        # Florida Keys -> northern Canada / Alaska
LNG_RANGE = (-166.0, -52.0)     # Alaska -> Newfoundland
WORKERS = 8
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": url,
}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
FUEL_NAMES = {"UNL": "Unleaded", "PLUS": "Midgrade", "MID": "Midgrade", "SUP": "Premium",
              "DSL": "Diesel", "AUTODSL": "Auto Diesel", "AUTO DSL": "Auto Diesel",
              "#1DSL": "#1 Diesel", "DYEDDSL": "Dyed Diesel", "USLD": "Ultra Low Sulfur Diesel",
              "BIODSL": "Biodiesel", "REEFER": "Reefer Diesel", "#1REEFER": "#1 Reefer Diesel",
              "DEF": "DEF", "E15SUP": "E15 Premium", "KER": "Kerosene", "KERO": "Kerosene",
              "REC": "Ethanol-Free"}

_local = threading.local()


def session():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(HEADERS)
    return _local.s


def get_json(page_url, params=None, tries=4):
    for attempt in range(tries):
        try:
            r = session().get(page_url, params=params, timeout=120)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (400, 404):
                return None
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"failed: {page_url} {params or ''}")


# --------------------------------------------------------------------------- step 1: grid
def grid_points():
    lat_step = STEP_MILES / 69.0
    lat = LAT_RANGE[0]
    while lat <= LAT_RANGE[1] + 1e-9:
        lng_step = STEP_MILES / (69.17 * math.cos(math.radians(lat)))
        lng = LNG_RANGE[0]
        while lng <= LNG_RANGE[1] + lng_step:
            yield round(lat, 3), round(min(lng, LNG_RANGE[1]), 3)
            lng += lng_step
        lat += lat_step


def sweep():
    points = list(grid_points())
    print(f"Radius-searching {len(points)} grid points ({RADIUS} mi each)...")
    found = {}

    def work(pt):
        data = get_json(RADIUS_API, {"latitude": pt[0], "longitude": pt[1], "radius": RADIUS})
        return (data or {}).get("locations") or []

    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(work, p): p for p in points}
        for i, fut in enumerate(as_completed(futures), 1):
            for loc in fut.result():
                found[str(loc["locationId"])] = loc
            if i % 20 == 0 or i == len(points):
                print(f"  {i}/{len(points)} points - {len(found)} locations")
    return found


# --------------------------------------------------------------------------- step 2: details
def load_cache():
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_cache(cache):
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f)
    os.replace(tmp, CACHE_FILE)


def slim_offerings(detail):
    """Keep only what we use from each line of business' offerings."""
    out = {}
    for lob in (detail or {}).get("linesOfBusiness") or []:
        out[lob.get("lineOfBusinessSystemId")] = [
            {"code": o.get("offeringCode"), "name": (o.get("description") or "").strip(),
             "public": "Public Facing Offerings" in (o.get("categories") or []),
             "attrs": {a.get("description"): a.get("value") for a in o.get("offeringAttributes") or []}}
            for o in lob.get("offerings") or []]
    return out


def fetch_details(ids, cache):
    todo = [i for i in ids if i not in cache]
    print(f"\nDetails: {len(ids)} locations, {len(ids) - len(todo)} cached, {len(todo)} to fetch")
    failed = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(get_json, DETAIL_API.format(i)): i for i in todo}
        for n, fut in enumerate(as_completed(futures), 1):
            try:
                cache[futures[fut]] = slim_offerings(fut.result())
            except Exception:  # noqa: BLE001
                failed += 1
            if n % 200 == 0 or n == len(todo):
                save_cache(cache)
                print(f"  {n}/{len(todo)} fetched ({failed} failed)")
    if failed:
        print(f"{failed} detail pages failed - run again to retry them")
    return cache


# --------------------------------------------------------------------------- output
def format_hours(lob):
    if lob.get("is24Hours"):
        return "Open 24 Hours"
    by_day = {h.get("dayOfTheWeek"): f"{h.get('from')} - {h.get('to')}"
              for h in lob.get("hoursOfOperation") or [] if h.get("from")}
    if not by_day:
        return ""
    if len(by_day) == 7 and len(set(by_day.values())) == 1:
        only = next(iter(by_day.values()))
        return "Open 24 Hours" if only == "12:00 AM - 12:00 AM" else f"Mon-Sun: {only}"
    return "; ".join(f"{d[:3]}: {by_day.get(d, 'Closed')}" for d in DAYS)


def offering_value(offerings, code, attr="Quantity"):
    for o in offerings:
        if o["code"] == code:
            return o["attrs"].get(attr) or "Yes"
    return ""


def to_record(loc, detail):
    lobs = loc.get("linesOfBusiness") or []
    primary = next((b for b in lobs if b.get("isPrimaryLineOfBusiness")), lobs[0] if lobs else {})
    others = [b for b in lobs if b is not primary and b.get("isPublicFacing")
              and (b.get("lobPublicDescription") or "").strip()]
    offerings = [o for b in lobs for o in (detail or {}).get(b.get("lineOfBusinessSystemId"), [])]
    public = list(dict.fromkeys(o["name"] for o in offerings if o["public"] and o["name"]))
    fuels = list(dict.fromkeys(FUEL_NAMES.get((f.get("name") or "").upper(), f.get("name"))
                               for f in loc.get("fuelPrices") or [] if f.get("name")))
    parking = {p.get("vehicleType"): p.get("totalSpaces") for p in loc.get("parking") or []}
    brand = primary.get("dieselBrandDescription") or primary.get("gasolineBrandDescription") or ""
    country = loc.get("country") or primary.get("country") or ""
    loc_id = loc.get("locationId")
    return {
        "Store Number": loc_id,
        "Store Name": f"{primary.get('lobPublicDescription') or ''} #{loc_id}".strip(),
        "Brand": brand,
        "Store Type": primary.get("lobPublicDescription"),
        "Dealer": "Yes" if primary.get("isDealer") or primary.get("isLicensee") else "No",
        "Address": ", ".join(p for p in (loc.get("address1"), loc.get("address2")) if p),
        "City": loc.get("city"),
        "State": loc.get("state"),
        "Zip": loc.get("postalCode"),
        "Country": {"United States": "US", "Canada": "CA"}.get(country, country),
        "Phone": primary.get("phone"),
        "Latitude": primary.get("latitude"),
        "Longitude": primary.get("longitude"),
        "Interstate / Exit": loc.get("interstate"),
        "Status": loc.get("statusDetail") or loc.get("status"),
        "Open Date": primary.get("openDate"),
        "Store Hours": format_hours(primary),
        "24 Hours": "Yes" if format_hours(primary) == "Open 24 Hours" else "No",
        "Diesel Lanes": "Yes" if loc.get("hasDieselLanes") else "No",
        "RV Friendly": "Yes" if loc.get("isRvFriendly") else "No",
        "Square Footage": offering_value(offerings, "483", "Travel Center Square Footage"),
        "Truck Parking Spaces": parking.get("Truck") or offering_value(offerings, "337"),
        "Showers": offering_value(offerings, "322"),
        "Fuel Types": "; ".join(fuels),
        "Restaurants & Services": "; ".join(dict.fromkeys(b["lobPublicDescription"].strip() for b in others)),
        "Amenities": "; ".join(public),
        "Store Page": f"{SITE}/locations/{loc_id}",
    }


def scrape(use_cache=False):
    """Return every location as a DataFrame (used by the location monitor).
    The monitor uses use_cache=False so store details are fetched fresh."""
    locations = sweep()
    cache = fetch_details(sorted(locations), load_cache() if use_cache else {})

    df = pd.DataFrame([to_record(loc, cache.get(i)) for i, loc in locations.items()])
    df = df.drop_duplicates(subset="Store Number")
    df = df.sort_values(["Country", "State", "City", "Store Number"]).reset_index(drop=True)
    return df


def main():
    start = time.time()
    df = scrape(use_cache=True)
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["Store Type"].value_counts().to_string())
    print(df["Country"].value_counts().to_string())
    print(df[["Store Number", "Store Type", "City", "State", "Phone", "Store Hours"]].head(10).to_string())


if __name__ == "__main__":
    main()
