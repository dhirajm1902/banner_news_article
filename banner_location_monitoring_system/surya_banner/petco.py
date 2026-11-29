"""
Petco - store locations scraper (US + Puerto Rico).

stores.petco.com is a Yext store directory. Its sitemap
(https://stores.petco.com/sitemap.xml -> sitemap1.xml, sitemap2.xml) lists one
main page per store:
    https://stores.petco.com/{st}/{city}/pet-supplies-{city}-{st}-{storeId}.html
(plus service sub-pages like full-service-grooming-..., which we skip).

Each store page has schema.org JSON-LD (@type PetStore) with name, address,
phone, geo, openingHours and a "department" list (Dog Grooming, Dog Training,
Vaccination Clinic, Animal Hospital, Aquatics Department, ...) with their own
hours. The description sentence also lists services such as Self-Service Dog Wash.

Parsed records are cached in ./petco_cache/ so re-runs skip stores already
downloaded (delete the folder to refresh everything).
"""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

SITEMAP_INDEX = "https://stores.petco.com/sitemap.xml"
OUTPUT_CSV = "petco_locations.csv"
CACHE_DIR = "petco_cache"
WORKERS = 4      # parallel requests - keep small to be polite
DELAY = 0.5      # seconds each worker waits between requests
RETRIES = 3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}

STORE_URL_RE = re.compile(
    r"https://stores\.petco\.com/[a-z]{2}/[^/<]+/pet-supplies-[^<]*?-(\d+)\.html"
)
LDJSON_RE = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
DAY_ABBR = {"Mo": "Mon", "Tu": "Tue", "We": "Wed", "Th": "Thu", "Fr": "Fri", "Sa": "Sat", "Su": "Sun"}

# department name -> output column
DEPARTMENTS = {
    "Grooming": "grooming",
    "Dog Training": "training",
    "Vaccination Clinic": "vaccination",
    "Animal Hospital": "hospital",
    "Aquatics": "aquatics",
}


# --------------------------------------------------------------------------
def get_store_urls(session):
    idx = session.get(SITEMAP_INDEX, headers=HEADERS, timeout=60)
    idx.raise_for_status()
    urls = {}
    for sm in re.findall(r"<loc>([^<]+)</loc>", idx.text):
        r = session.get(sm.strip(), headers=HEADERS, timeout=120)
        r.raise_for_status()
        for m in STORE_URL_RE.finditer(r.text):
            urls.setdefault(m.group(1), m.group(0))
    return urls  # {store_id: url}


def find_petstore(html):
    for block in LDJSON_RE.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        items = data.get("@graph", [data]) if isinstance(data, dict) else data
        for it in items:
            if isinstance(it, dict) and it.get("@type") in ("PetStore", "Store", "LocalBusiness") \
                    and it.get("address"):
                return it
    return None


def fetch_store(session, store_id, url, use_cache=True):
    cache_file = os.path.join(CACHE_DIR, f"{store_id}.json")
    if use_cache and os.path.exists(cache_file):
        with open(cache_file, encoding="utf-8") as f:
            return json.load(f)

    last_err = None
    for attempt in range(RETRIES):
        try:
            time.sleep(DELAY * (attempt + 1))
            r = session.get(url, headers=HEADERS, timeout=60)
            if r.status_code in (404, 410):
                return {"_id": store_id, "_url": url, "_error": str(r.status_code)}
            r.raise_for_status()
            store = find_petstore(r.text)
            if store is None:
                last_err = "store JSON-LD not found"
                continue
            # keep only the fields we use (pages are ~800 KB)
            keep = {k: store.get(k) for k in
                    ("name", "address", "telephone", "geo", "openingHours",
                     "department", "description", "url")}
            result = {"_id": store_id, "_url": url, "store": keep}
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(result, f)
            return result
        except requests.RequestException as e:
            last_err = str(e)
    return {"_id": store_id, "_url": url, "_error": last_err}


# --------------------------------------------------------------------------
def fmt_hours(spec):
    """['Mo,Tu,We 08:00-16:30', 'Su 09:00-18:00'] -> 'Mon-Wed 8:00 AM - 4:30 PM; Sun ...'"""
    def t12(t):
        h, m = map(int, t.split(":"))
        return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"

    out = []
    for item in spec or []:
        m = re.match(r"([A-Za-z,\-]+)\s+(\d{2}:\d{2})-(\d{2}:\d{2})", item)
        if not m:
            out.append(item)
            continue
        codes = m.group(1).split(",")
        days = [DAY_ABBR.get(d, d) for d in codes]
        order = list(DAY_ABBR)
        idx = [order.index(c) for c in codes if c in order]
        consecutive = len(idx) == len(codes) and idx == list(range(idx[0], idx[0] + len(idx)))
        day_txt = f"{days[0]}-{days[-1]}" if len(days) > 2 and consecutive else ", ".join(days)
        if m.group(2) == m.group(3) == "00:00":
            out.append(f"{day_txt}: Closed")
        else:
            out.append(f"{day_txt}: {t12(m.group(2))} - {t12(m.group(3))}")
    return "; ".join(out)


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def services_from_description(desc):
    """'...services including Full-Service Grooming, Dog Training, ... in one convenient location.'"""
    m = re.search(r"including (.+?) in one", desc or "")
    return [s.strip() for s in m.group(1).split(",")] if m else []


def build_record(result):
    s = result["store"]
    addr = s.get("address") or {}
    geo = s.get("geo") or {}
    depts = {d.get("name", ""): d for d in (s.get("department") or []) if isinstance(d, dict)}
    services = services_from_description(s.get("description"))

    def dept(key):
        return next((d for name, d in depts.items() if key.lower() in name.lower()), None)

    def yn(key, alt=None):
        found = dept(key) or any((alt or key).lower() in x.lower() for x in services)
        return "Yes" if found else "No"

    def dept_hours(key):
        d = dept(key)
        return fmt_hours(d.get("openingHours")) if d else ""

    name = s.get("name") or "Petco"
    return {
        "Store ID": result["_id"],
        "Store Name": name,
        "Address": addr.get("streetAddress", ""),
        "City": addr.get("addressLocality", ""),
        "State": addr.get("addressRegion", ""),
        "Zip": addr.get("postalCode", ""),
        "Country": addr.get("addressCountry", ""),
        "Phone": format_phone(s.get("telephone")),
        "Latitude": geo.get("latitude"),
        "Longitude": geo.get("longitude"),
        "Store Hours": fmt_hours(s.get("openingHours")),
        "Grooming": yn("Grooming"),
        "Grooming Hours": dept_hours("Grooming"),
        "Dog Training": yn("Dog Training"),
        "Vaccination Clinic": yn("Vaccination"),
        "Vet Hospital": yn("Hospital"),
        "Vet Hospital Hours": dept_hours("Hospital"),
        "Self-Service Dog Wash": yn("Dog Wash"),
        "Aquatics": yn("Aquatics"),
        "Services": "; ".join(services) or "; ".join(depts),
        "Store Page": result["_url"],
    }


def scrape(use_cache=False):
    """Return every location as a DataFrame (used by the location monitor).

    The monitor passes use_cache=False so every store page is fetched fresh
    (cached pages would hide changes). Pages that fail are counted in
    df.attrs["failed_pages"] so removals in that run get flagged for review."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    session = requests.Session()

    urls = get_store_urls(session)
    print(f"Found {len(urls)} store pages in sitemap")

    results = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(fetch_store, session, i, u, use_cache) for i, u in urls.items()]
        for n, fut in enumerate(as_completed(futures), 1):
            results.append(fut.result())
            if n % 100 == 0 or n == len(futures):
                print(f"  {n}/{len(futures)} done")

    ok = [r for r in results if "store" in r]
    failed = [r for r in results if "store" not in r]

    df = pd.DataFrame([build_record(r) for r in ok]).drop_duplicates(subset="Store ID")
    df = df.sort_values(["State", "City", "Store ID"]).reset_index(drop=True)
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
            print(f"  {r['_id']}: {r.get('_error')}  {r['_url']}")
    print(df["State"].value_counts().head(15).to_string())


if __name__ == "__main__":
    main()
