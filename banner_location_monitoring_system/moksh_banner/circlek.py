"""
Circle K (US) - station locations scraper.

circlek.com is a Drupal site with no bot wall, so plain requests work.

    /stations              -> one page listing every US station
                              ("<street>, <city>, <state>, US" linked to /station/<slug>)
    /station/<slug>        -> station detail page with schema.org GasStation
                              microdata: street, city, zip, phone, Google-Maps
                              lat/lng, weekly opening hours, internal node id

We read the list, then fetch every detail page in parallel. Parsed pages are
cached in circlek_cache.json so an interrupted run resumes where it stopped.
"""
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape

import pandas as pd
import requests

SITE = "https://www.circlek.com"
url = SITE + "/stations"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "circlek_locations.csv")
CACHE_FILE = os.path.join(HERE, "circlek_cache.json")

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
            r = session().get(page_url, timeout=30)
            if r.status_code == 200:
                return r.text
            if r.status_code == 404:
                return None
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"failed: {page_url}")


def clean(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


# --------------------------------------------------------------------------- list page
def station_list():
    html = get(url)
    stations = {}
    for path, label in re.findall(r'<a href="(/station/[^"]+)">([^<]+)</a>', html):
        parts = [p.strip() for p in unescape(label).split(",")]
        if path in stations:
            continue
        stations[path] = {
            "path": path,
            "list_address": ", ".join(parts[:-3]) if len(parts) >= 4 else label,
            "list_city": parts[-3] if len(parts) >= 4 else "",
            "list_state": parts[-2] if len(parts) >= 3 else "",
            "list_country": parts[-1] if parts else "",
        }
    return list(stations.values())


# --------------------------------------------------------------------------- detail page
def prop(html, name):
    m = re.search(rf'itemprop="{name}"[^>]*>(.*?)</', html, re.S)
    return clean(m.group(1)) if m else ""


def parse_station(html):
    block = html[html.find('itemtype="https://schema.org/GasStation"'):]
    block = block[:block.find("</main>")] if "</main>" in block else block
    geo = re.search(r"google\.com/maps/dir//(-?[\d.]+),(-?[\d.]+)", block)
    node = re.search(r'"currentPath":"station\\/(\d+)"', html)
    hours = {}
    for day, val in re.findall(
            r"<td[^>]*>\s*(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s*</td>\s*"
            r'<td itemprop="openingHours"[^>]*>(.*?)</td>', block, re.S):
        hours[day] = clean(val)
    title = re.search(r"<h1[^>]*>(.*?)</h1>", block, re.S)
    return {
        "node": node.group(1) if node else "",
        "name": clean(title.group(1)) if title else "",
        "street": prop(block, "streetAddress"),
        "city": prop(block, "addressLocality"),
        "region": prop(block, "addressRegion"),
        "zip": prop(block, "postalCode"),
        "country": prop(block, "addressCountry"),
        "phone": prop(block, "telephone"),
        "lat": geo.group(1) if geo else "",
        "lng": geo.group(2) if geo else "",
        "hours": hours,
    }


# --------------------------------------------------------------------------- cache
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


def collect(stations, cache):
    todo = [s["path"] for s in stations if s["path"] not in cache]
    print(f"{len(stations)} stations listed, {len(stations) - len(todo)} cached, "
          f"{len(todo)} to fetch")
    failed = []

    def work(path):
        html = get(SITE + path)
        return path, (parse_station(html) if html else {"missing": True})

    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(work, p) for p in todo]
        for i, fut in enumerate(as_completed(futures), 1):
            try:
                path, data = fut.result()
                cache[path] = data
            except Exception as e:  # noqa: BLE001
                failed.append(str(e))
            if i % 200 == 0 or i == len(todo):
                save_cache(cache)
                print(f"  {i}/{len(todo)} fetched ({len(failed)} failed)")
    if failed:
        print(f"{len(failed)} pages failed - run again to retry them")
    return cache


# --------------------------------------------------------------------------- output
def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else (phone or "")


def format_hours(hours):
    vals = {d: hours.get(d, "") for d in DAYS}
    known = {d: v for d, v in vals.items() if v and v != "-"}
    if not known:
        return ""
    if len(known) == 7 and len(set(known.values())) == 1:
        only = next(iter(known.values()))
        if re.search(r"open 24|24\s*h", only, re.I) or re.fullmatch(
                r"00:00\s*-\s*(24:00|23:59|00:00)", only):
            return "Open 24 Hours"
        return f"Mon-Sun: {only}"
    return "; ".join(f"{d[:3]}: {vals[d] if vals[d] and vals[d] != '-' else 'N/A'}" for d in DAYS)


def to_record(s, d):
    hours = format_hours(d.get("hours") or {})
    return {
        "Store ID": d.get("node"),
        "Store Name": d.get("name") or "Circle K",
        "Brand": "Circle K",
        "Address": d.get("street") or s["list_address"],
        "City": d.get("city") or s["list_city"],
        "State": d.get("region") or s["list_state"],
        "Zip": d.get("zip"),
        "Country": d.get("country") or s["list_country"] or "US",
        "Phone": format_phone(d.get("phone")),
        "Latitude": d.get("lat"),
        "Longitude": d.get("lng"),
        "Store Hours": hours,
        "24 Hours": "Yes" if hours == "Open 24 Hours" else "No",
        "Store Page": SITE + s["path"],
    }


def scrape(use_cache=False):
    """Return every location as a DataFrame (used by the location monitor).

    The monitor uses use_cache=False so every station page is fetched fresh
    (cached pages would hide changes). Stations whose page failed to load are
    counted in df.attrs["failed_pages"] so removals in that run are flagged."""
    stations = station_list()
    cache = collect(stations, load_cache() if use_cache else {})

    rows = [to_record(s, cache[s["path"]]) for s in stations
            if s["path"] in cache and not cache[s["path"]].get("missing")]
    df = pd.DataFrame(rows).drop_duplicates(subset="Store Page")
    df = df.sort_values(["State", "City", "Address"]).reset_index(drop=True)
    df.attrs["failed_pages"] = sum(1 for s in stations if s["path"] not in cache)
    df.attrs["listed"] = len(stations)
    df.attrs["missing"] = sum(1 for s in stations if cache.get(s["path"], {}).get("missing"))
    return df


def main():
    start = time.time()
    df = scrape(use_cache=True)
    stations, missing = range(df.attrs["listed"]), df.attrs["missing"]
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} stations (list has {len(stations)}, {missing} pages 404) "
          f"-> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["State"].value_counts().to_string())
    print(df[["Store ID", "Address", "City", "State", "Zip", "Phone", "Store Hours"]].head(10).to_string())


if __name__ == "__main__":
    main()
