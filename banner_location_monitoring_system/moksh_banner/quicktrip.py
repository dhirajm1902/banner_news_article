"""
QuikTrip - store locations scraper.

locations.quiktrip.com is a Yext Pages site, no bot wall, so plain requests work.

    /sitemap.xml -> /sitemap1.xml  every page: states, cities, stores and
                                   per-store sub-pages (/breakfast, /pizza ...)
    /<st>/<city>/<street-slug>     one store page, with
        - schema.org JSON-LD (AutomotiveBusiness): address, phone, weekly
          store hours, payment methods, offered services
        - Yext "certified fact" JSON-LD: latitude / longitude
        - visible HTML: "QuikTrip STORE #7208", kitchen hours and the
          "At This Location", "LOCATION SERVICES" and "FUEL TYPES" lists

Store pages are the sitemap URLs with exactly 3 path parts. They are fetched
in parallel; parsed results are cached in quiktrip_cache.json so a re-run resumes.
"""
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
from urllib.parse import urlparse

import pandas as pd
import requests

SITE = "https://locations.quiktrip.com"
url = SITE + "/"
SITEMAP = SITE + "/sitemap.xml"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "quiktrip_locations.csv")
CACHE_FILE = os.path.join(HERE, "quiktrip_cache.json")

WORKERS = 8
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

_local = threading.local()


def session():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(HEADERS)
    return _local.s


def get(page_url, tries=4):
    for attempt in range(tries):
        try:
            r = session().get(page_url, timeout=60)
            if r.status_code == 200:
                return r.text
            if r.status_code in (404, 410):
                return None
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"failed: {page_url}")


def clean(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


# --------------------------------------------------------------------------- sitemap
def store_urls():
    index = get(SITEMAP)
    maps = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", index)
    urls = []
    for sm in maps:
        urls += re.findall(r"<loc>\s*([^<]+?)\s*</loc>", get(sm))
    stores = sorted({u.rstrip("/") for u in urls
                     if len([p for p in urlparse(u).path.split("/") if p]) == 3})
    return stores


# --------------------------------------------------------------------------- store page
def json_ld(html):
    out = []
    for raw in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            out.append(json.loads(raw))
        except ValueError:
            pass
    return out


def section(html, heading):
    """Items listed under an <h3>heading</h3>: <li> items, or link buttons."""
    m = re.search(rf">\s*{re.escape(heading)}\s*</h3>(.*?)(?=<h3|</section>)", html, re.S | re.I)
    if not m:
        return []
    body = m.group(1)
    items = re.findall(r"<li[^>]*>(.*?)</li>", body, re.S) or re.findall(r"<a[^>]*>(.*?)</a>", body, re.S)
    return [x for x in (clean(re.sub(r"<svg.*?</svg>", "", i, flags=re.S)) for i in items) if x]


def hours_table(html, heading):
    m = re.search(rf">\s*{re.escape(heading)}\s*</h3>(.*?)(?=<h3|</section>)", html, re.S | re.I)
    if not m:
        return {}
    rows = re.findall(r'HoursTable-day">([^<]+)</span><span class="HoursTable-intervals">(.*?)</span></div>',
                      m.group(1), re.S)
    return {d.strip(): " , ".join(clean(x) for x in re.findall(
        r'HoursTable-interval">(.*?)</span>', iv, re.S)) or clean(iv) for d, iv in rows}


def parse_store(html):
    biz, geo = {}, {}
    for block in json_ld(html):
        for node in block.get("@graph", [block]):
            if node.get("@type") in ("AutomotiveBusiness", "GasStation", "ConvenienceStore", "LocalBusiness"):
                biz = node
        subj = block.get("credentialSubject") or {}
        if subj.get("geo"):
            geo = subj["geo"]
    store_no = re.search(r"STORE\s*#\s*(\d+)", html) or re.search(r"QuikTrip\s*#\s*(\d+)", biz.get("description", ""))
    weekly = {}
    for spec in biz.get("openingHoursSpecification") or []:
        if spec.get("validFrom"):
            continue
        days = spec.get("dayOfWeek")
        for d in days if isinstance(days, list) else [days]:
            weekly[(d or "").rsplit("/", 1)[-1]] = (spec.get("opens"), spec.get("closes"))
    return {
        "store_number": store_no.group(1) if store_no else "",
        "name": biz.get("name", ""),
        "address": biz.get("address") or {},
        "phone": biz.get("telephone", ""),
        "lat": geo.get("latitude"), "lng": geo.get("longitude"),
        "hours": weekly,
        "kitchen_hours": hours_table(html, "KITCHEN OPEN HOURS"),
        "payment": biz.get("paymentAccepted", ""),
        "offers": [o.get("itemOffered", {}).get("name") for o in
                   (biz.get("hasOfferCatalog") or {}).get("itemListElement") or []],
        "at_location": section(html, "At This Location"),
        "services": section(html, "LOCATION SERVICES"),
        "fuel": section(html, "FUEL TYPES"),
    }


# --------------------------------------------------------------------------- cache / fetch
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


def collect(urls, cache):
    todo = [u for u in urls if u not in cache]
    print(f"{len(urls)} store pages in sitemap, {len(urls) - len(todo)} cached, {len(todo)} to fetch")
    failed = 0

    def work(u):
        html = get(u)
        return u, (parse_store(html) if html else {"missing": True})

    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(work, u) for u in todo]
        for i, fut in enumerate(as_completed(futures), 1):
            try:
                u, data = fut.result()
                cache[u] = data
            except Exception:  # noqa: BLE001
                failed += 1
            if i % 100 == 0 or i == len(todo):
                save_cache(cache)
                print(f"  {i}/{len(todo)} fetched ({failed} failed)")
    if failed:
        print(f"{failed} pages failed - run again to retry them")
    return cache


# --------------------------------------------------------------------------- output
def fmt_time(t):
    h, m = (int(x) for x in t.split(":")[:2])
    return f"{(h % 12) or 12}:{m:02d}{'AM' if h < 12 else 'PM'}"


def format_hours(weekly):
    by_day = {}
    for d, (o, c) in weekly.items():
        if o and c:
            by_day[d] = ("Open 24 Hours" if o == "00:00" and c in ("23:59", "24:00", "00:00")
                         else f"{fmt_time(o)}-{fmt_time(c)}")
    if not by_day:
        return ""
    if len(by_day) == 7 and len(set(by_day.values())) == 1:
        only = next(iter(by_day.values()))
        return only if only == "Open 24 Hours" else f"Mon-Sun: {only}"
    return "; ".join(f"{d[:3]}: {by_day.get(d, 'Closed')}" for d in DAYS)


def format_text_hours(by_day):
    if not by_day:
        return ""
    if len(set(by_day.values())) == 1 and len(by_day) == 7:
        return f"Mon-Sun: {next(iter(by_day.values()))}"
    return "; ".join(f"{d[:3]}: {by_day[d]}" for d in DAYS if d in by_day)


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else (phone or "")


def to_record(page_url, d):
    a = d.get("address") or {}
    hours = format_hours({k: tuple(v) for k, v in (d.get("hours") or {}).items()})
    everything = {x.lower() for x in (d.get("services") or []) + (d.get("fuel") or []) + (d.get("offers") or [])}
    yn = lambda cond: "Yes" if cond else "No"  # noqa: E731
    return {
        "Store Number": d.get("store_number"),
        "Store Name": f"QuikTrip #{d['store_number']}" if d.get("store_number") else (d.get("name") or "QuikTrip"),
        "Brand": "QuikTrip",
        "Address": re.sub(r"\s+", " ", a.get("streetAddress") or "").strip(),
        "City": a.get("addressLocality"),
        "State": a.get("addressRegion"),
        "Zip": a.get("postalCode"),
        "Country": a.get("addressCountry") or "US",
        "Phone": format_phone(d.get("phone")),
        "Latitude": d.get("lat"),
        "Longitude": d.get("lng"),
        "Store Hours": hours,
        "Kitchen Hours": format_text_hours(d.get("kitchen_hours") or {}),
        "24 Hours": yn(hours == "Open 24 Hours"),
        "Truck Services": yn(any(k in x for x in everything
                                 for k in ("diesel", "def", "scale", "truck"))),
        "Car Wash": yn(any("car wash" in x for x in everything)),
        "At This Location": "; ".join(d.get("at_location") or []),
        "Location Services": "; ".join(d.get("services") or []),
        # the site's "FUEL TYPES" list only ever holds Bulk DEF / Certified Scales
        "Fuel / Truck Services": "; ".join(d.get("fuel") or []),
        "Payment Accepted": (d.get("payment") or "").replace(",", "; "),
        "Store Page": page_url,
    }


def scrape(use_cache=False):
    """Return every location as a DataFrame (used by the location monitor).

    The monitor uses use_cache=False so every store page is fetched fresh.
    Pages that failed to load are counted in df.attrs["failed_pages"]."""
    urls = store_urls()
    cache = collect(urls, load_cache() if use_cache else {})

    rows = [to_record(u, cache[u]) for u in urls if u in cache and not cache[u].get("missing")]
    df = pd.DataFrame(rows).drop_duplicates(subset="Store Page")
    df = df.sort_values(["State", "City", "Address"]).reset_index(drop=True)
    df.attrs["failed_pages"] = sum(1 for u in urls if u not in cache)
    df.attrs["listed"] = len(urls)
    df.attrs["missing"] = sum(1 for u in urls if cache.get(u, {}).get("missing"))
    return df


def main():
    start = time.time()
    df = scrape(use_cache=True)
    urls, missing = range(df.attrs["listed"]), df.attrs["missing"]
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} stores (sitemap has {len(urls)}, {missing} pages gone) "
          f"-> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["State"].value_counts().to_string())
    print(df[["Store Number", "Address", "City", "State", "Zip", "Phone", "Store Hours"]].head(10).to_string())


if __name__ == "__main__":
    main()
