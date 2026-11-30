"""
7-Eleven - store locations scraper (Playwright, drives the real locator UI).

https://www.7-eleven.com/locator loads stores with JavaScript. When you type a
city / ZIP into "Find Your Store" and press Search, the page itself calls
    POST /api/v5/stores/search   {"lat", "lon", "radius", "limit": 30, ...}
and gets back JSON for the nearest stores.

This script does exactly what a person would do: types each search term from
SEARCHES into the box, presses Enter, and records the JSON responses the page
receives. Results from all searches are merged by store ID.

Each search returns the page's normal ~30 nearest stores, so list the cities /
ZIPs you need in SEARCHES (or put one per line in searches.txt next to this file).
"""
import json
import os
import time

import pandas as pd
from playwright.sync_api import sync_playwright

url = "https://www.7-eleven.com/locator"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "seven_eleven_locations.csv")
SEARCHES_FILE = os.path.join(HERE, "searches.txt")

# Default search terms (used if searches.txt doesn't exist). Edit freely.
SEARCHES = [
    "Dallas, TX",
    "Fort Worth, TX",
    "Irving, TX",
]

PAUSE = 2.0  # seconds between searches - keep it human-paced


def load_searches():
    if os.path.exists(SEARCHES_FILE):
        with open(SEARCHES_FILE, encoding="utf-8") as f:
            terms = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
        if terms:
            return terms
    return SEARCHES


def format_phone(phone):
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else (phone or "")


def to_record(s, search_term):
    fuel = (s.get("fuel_data") or {}).get("grades") or []
    services = [x.get("title") for x in (s.get("services") or []) if x.get("title")]
    return {
        "Store ID": s.get("id"),
        "Store Name": f"7-Eleven {s.get('name') or ''}".strip(),
        "Brand": (s.get("brand_info") or {}).get("title") or (s.get("brand") or {}).get("slug"),
        "Address": s.get("address"),
        "City": s.get("city"),
        "State": s.get("state"),
        "Zip": s.get("postal_code") or s.get("zip"),
        "Country": s.get("country"),
        "Phone": format_phone(s.get("phone")),
        "Latitude": s.get("lat"),
        "Longitude": s.get("lon"),
        "Hours": (s.get("hours") or {}).get("message") or "",
        "Franchise": "Yes" if s.get("franchise") else "No",
        "Fuel": "Yes" if fuel else "No",
        "Fuel Prices": "; ".join(f"{g.get('name')}: {g.get('price_label')}" for g in fuel),
        "Features": "; ".join(dict.fromkeys(s.get("features") or [])),
        "Services": "; ".join(dict.fromkeys(services)),
        "Store Page": s.get("seo_web_url"),
        "Found Via Search": search_term,
    }


def main():
    start = time.time()
    searches = load_searches()
    stores = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()

        captured = []

        def on_response(resp):
            if "/api/v5/stores/search" in resp.url and resp.request.method == "POST":
                try:
                    captured.append(resp.json())
                except Exception:  # noqa: BLE001
                    pass

        page.on("response", on_response)

        print("Opening locator...")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        box = page.locator('input[placeholder*="Street" i]:visible').first

        for i, term in enumerate(searches, 1):
            captured.clear()
            box.fill(term)
            box.press("Enter")
            try:
                page.wait_for_response(
                    lambda r: "/api/v5/stores/search" in r.url, timeout=20000
                )
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(1500)  # let any follow-up response land

            found = [s for data in captured for s in (data.get("results") or [])]
            new = 0
            for s in found:
                if s.get("id") not in stores:
                    stores[s["id"]] = to_record(s, term)
                    new += 1
            print(f"  [{i}/{len(searches)}] {term}: {len(found)} stores ({new} new) - total {len(stores)}")
            time.sleep(PAUSE)

        browser.close()

    df = pd.DataFrame(list(stores.values()))
    if not df.empty:
        df = df.sort_values(["State", "City", "Address"]).reset_index(drop=True)
        df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"\nScraped {len(df)} unique stores -> {OUTPUT_CSV} in {time.time() - start:.0f}s")


if __name__ == "__main__":
    main()
