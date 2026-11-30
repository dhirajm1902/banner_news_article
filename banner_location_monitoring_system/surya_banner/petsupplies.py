"""
Pet Supplies Plus - store locations scraper.

The store-locator page (petsuppliesplus.com/store-locator) blocks scripts, but
every store has its own public page listed in the sitemap:
    https://www.petsuppliesplus.com/sitemap.xml
      -> .../psp-custom/sitemap.xml
      -> https://www.petsuppliesplus.com/store/{state}/{city}/{num}-{city}/{num}

Each store page is a Next.js app; its "flight" data (self.__next_f.push(...))
holds the full store record:
    {"ID":"A-4547","FirstName":"Athens","Street1":..,"City":..,"State":..,"Zip":..,
     "Phone":..,"xp":{"Email":..,"Latitude":..,"Longitude":..,"StoreServices":[..],
     "StoreHours":[{"Day":1,"OpenTime":..,"CloseTime":..}],"Closed":..,"OpenDate":..}}
plus the service catalogue (serviceId -> name) used to decode StoreServices.

Fetched store records are cached in ./psp_cache/ so re-runs skip stores
already downloaded (delete the folder to refresh everything).

The site refuses GitHub Actions' servers (403 on the sitemap). When that
happens the whole run switches to the Zyte API (../zyte_fetch.py).
"""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import sys
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zyte_fetch import ZyteSession, zyte_available  # noqa: E402

SITEMAP_INDEX = "https://www.petsuppliesplus.com/sitemap.xml"
OUTPUT_CSV = "petsuppliesplus_locations.csv"
CACHE_DIR = "psp_cache"
WORKERS = 4          # parallel requests - keep this small to be polite
DELAY = 0.5          # seconds each worker waits between requests
RETRIES = 3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}

STORE_URL_RE = re.compile(r"https://www\.petsuppliesplus\.com/store/[^/<]+/[^/<]+/[^/<]+/(\d+)")
FLIGHT_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
DAY_NAMES = {1: "Sunday", 2: "Monday", 3: "Tuesday", 4: "Wednesday",
             5: "Thursday", 6: "Friday", 7: "Saturday"}

# fallback catalogue (taken from the site); refreshed from the pages at runtime
SERVICE_NAMES = {
    1: "Dog Wash", 2: "Grooming", 3: "Training", 4: "Live Fish", 5: "Live Small Pets",
    6: "Live Crickets", 7: "Visiting Pet Care Clinic", 8: "Curbside Pickup",
    9: "VIP Petcare Wellness Center", 10: "Deliver from Store", 12: "Autoship",
    13: "Bakery", 14: "Boutique", 15: "Nail Bar", 16: "Doggy Day Camp",
    17: "Recycling Program",
}


# --------------------------------------------------------------------------
def get_store_urls(session):
    idx = session.get(SITEMAP_INDEX, headers=HEADERS, timeout=60)
    idx.raise_for_status()
    child_maps = re.findall(r"<loc>([^<]+)</loc>", idx.text)
    urls = {}
    for sm in child_maps:
        for m in STORE_URL_RE.finditer(fetch_child_sitemap(session, sm)):
            urls.setdefault(m.group(1), m.group(0))
    return urls  # {store_number: url}


def fetch_child_sitemap(session, sm):
    """The child sitemap is a ~17 MB file on Sitecore's CDN (edge.sitecorecloud.io),
    not on the site that blocks GitHub - and too large for Zyte. Fetch it directly;
    in Zyte mode, if that fails too, reuse the store pages from the last CSV."""
    try:
        r = requests.get(sm, headers=HEADERS, timeout=180)
        r.raise_for_status()
        return r.text
    except requests.RequestException as exc:
        if not isinstance(session, ZyteSession) or not os.path.exists(OUTPUT_CSV):
            raise
        print(f"  child sitemap unavailable ({exc}) - using store pages from {OUTPUT_CSV}; "
              "brand-new stores will be missed this run")
        return "\n".join(pd.read_csv(OUTPUT_CSV, dtype=str)["Store Page"].dropna())


def decode_flight(html):
    return "".join(json.loads('"' + c + '"') for c in FLIGHT_RE.findall(html))


def extract_store(flight, number):
    """Find and decode the {"ID":"A-<number>",...} object."""
    dec = json.JSONDecoder()
    for m in re.finditer(r'\{"ID":"A-0*%s"' % int(number), flight):
        try:
            obj, _ = dec.raw_decode(flight, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj.get("xp"), dict):
            return obj
    return None


def extract_services(flight):
    found = {}
    for m in re.finditer(r'"serviceId":\{"value":(\d+)\}', flight):
        nm = re.search(r'"name":\{"value":"([^"]+)"\}', flight[m.end():m.end() + 3000])
        if nm:
            name = nm.group(1)
            found[int(m.group(1))] = "Nail Bar" if name == "nailBar" else name
    return found


def fetch_store(session, number, url, use_cache=True):
    cache_file = os.path.join(CACHE_DIR, f"{number}.json")
    if use_cache and os.path.exists(cache_file):
        with open(cache_file, encoding="utf-8") as f:
            return json.load(f)

    last_err = None
    for attempt in range(RETRIES):
        try:
            time.sleep(DELAY * (attempt + 1))
            r = session.get(url, headers=HEADERS, timeout=60)
            if r.status_code == 404:
                return {"_number": number, "_url": url, "_error": "404"}
            r.raise_for_status()
            flight = decode_flight(r.text)
            store = extract_store(flight, number)
            if store is None:
                last_err = "store data not found in page"
                continue
            result = {"_number": number, "_url": url, "store": store,
                      "services": extract_services(flight)}
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(result, f)
            return result
        except requests.RequestException as e:
            last_err = str(e)
    return {"_number": number, "_url": url, "_error": last_err}


# --------------------------------------------------------------------------
def fmt_time(t):
    try:
        return datetime.strptime(t, "%H:%M:%S").strftime("%I:%M %p").lstrip("0")
    except (TypeError, ValueError):
        return t or ""


def format_hours(hours):
    out = []
    for h in sorted(hours or [], key=lambda x: (x.get("Day", 0) % 7 == 1, x.get("Day", 0))):
        day = DAY_NAMES.get(h.get("Day"), str(h.get("Day")))
        o, c = h.get("OpenTime"), h.get("CloseTime")
        out.append(f"{day}: Closed" if o == c == "00:00:00" else f"{day}: {fmt_time(o)} - {fmt_time(c)}")
    # put Monday first, Sunday last
    order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    out.sort(key=lambda s: order.index(s.split(":")[0]) if s.split(":")[0] in order else 9)
    return "; ".join(out)


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_record(result, service_names):
    s = result["store"]
    xp = s.get("xp") or {}
    ids = [int(i) for i in (xp.get("StoreServices") or []) if str(i).isdigit()]
    names = [service_names.get(i, f"Service {i}") for i in sorted(ids)]
    has = lambda *sid: "Yes" if any(i in ids for i in sid) else "No"
    street = ", ".join(p for p in (s.get("Street1"), s.get("Street2")) if p)
    return {
        "Store Number": result["_number"],
        "Store Name": f"Pet Supplies Plus {s.get('FirstName') or s.get('City')}",
        "Address": street,
        "City": s.get("City"),
        "State": s.get("State"),
        "Zip": s.get("Zip"),
        "Country": s.get("Country"),
        "Phone": format_phone(s.get("Phone")),
        "Email": xp.get("Email", ""),
        "Latitude": to_float(xp.get("Latitude")),
        "Longitude": to_float(xp.get("Longitude")),
        "Hours": format_hours(xp.get("StoreHours")),
        "Time Zone": xp.get("TimeZone", ""),
        "Status": "Closed" if xp.get("Closed") else "Open",
        "Close Date": xp.get("CloseDate", ""),
        "Open Date": xp.get("OpenDate", ""),
        "Owner Group": xp.get("OwnerGroup", ""),
        "Franchise": "Yes" if "independently owned" in (xp.get("AboutStore") or "").lower() else "No",
        "Dog Wash": has(1),
        "Grooming": has(2),
        "Training": has(3),
        "Vet Clinic": has(7, 9),
        "Doggy Day Camp": has(16),
        "Nail Bar": has(15),
        "Curbside Pickup": has(8),
        "Delivery": has(10),
        "Services": "; ".join(names),
        "Store Page": result["_url"],
        "Facebook": xp.get("FacebookURL", ""),
        "Instagram": xp.get("InstagramURL", ""),
    }


def scrape(use_cache=False):
    """Return every location as a DataFrame (used by the location monitor).

    The monitor passes use_cache=False so every store page is fetched fresh
    (cached pages would hide changes). Pages that fail are counted in
    df.attrs["failed_pages"] so removals in that run get flagged for review."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    session, workers = requests.Session(), WORKERS
    try:
        urls = get_store_urls(session)
    except requests.HTTPError as exc:
        blocked = getattr(exc.response, "status_code", None) in (403, 429)
        if not (blocked and zyte_available()):
            raise
        print(f"Site blocked this machine ({exc}) - switching to the Zyte API")
        session, workers = ZyteSession(), 8
        urls = get_store_urls(session)
    print(f"Found {len(urls)} store pages in sitemap")

    results = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_store, session, n, u, use_cache): n for n, u in urls.items()}
        for i, fut in enumerate(as_completed(futures), 1):
            results.append(fut.result())
            if i % 50 == 0 or i == len(futures):
                print(f"  {i}/{len(futures)} done")

    service_names = dict(SERVICE_NAMES)
    for r in results:
        for k, v in (r.get("services") or {}).items():
            service_names[int(k)] = v

    ok = [r for r in results if "store" in r]
    failed = [r for r in results if "store" not in r]
    records = [build_record(r, service_names) for r in ok]

    df = pd.DataFrame(records).drop_duplicates(subset="Store Number")
    df = df.sort_values(["State", "City", "Store Name"]).reset_index(drop=True)
    df.attrs["failed_pages"] = len(failed)
    df.attrs["failed"] = failed
    return df


def main():
    df = scrape(use_cache=True)
    failed = df.attrs.get("failed", [])
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV}")
    if failed:
        print(f"{len(failed)} store pages failed (re-run to retry - cached ones are skipped):")
        for r in failed[:20]:
            print(f"  {r['_number']}: {r.get('_error')}  {r['_url']}")
    print(df["State"].value_counts().to_string())


if __name__ == "__main__":
    main()
