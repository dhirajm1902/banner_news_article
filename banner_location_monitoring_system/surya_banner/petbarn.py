"""
Pet's Barn - store locations scraper.

https://petsbarn.com/store-locations/ (BigCommerce) builds its store list with
JavaScript. Two data sources load on that page:

  1. Randem Retail store-selector API (primary, cleanest data):
       POST https://api.randemretail.online/public/api/location
       -> {"allStores":[{storeExternalId, storeName, street, city, state, zipCode,
           latitude, longitude, emailAddress, phone, timezone, storeType,
           operatingHours:[{day, operatingHours:[{fromTime,toTime}]}], ...}]}
     The page calls it itself, so we open the page with Playwright and capture
     that response.
  2. Elfsight Google-Maps widget (fallback, public GET, no browser needed):
       https://core.service.elfsight.com/p/boot/?page=...&w=<widget id>
     Its markers have name/address/phone/coordinates/hours but the text is
     hand-typed and messier, so it's only used if (1) fails.

Requires for (1): pip install playwright && playwright install chromium
"""
import re
from datetime import datetime

import pandas as pd
import requests
from bs4 import BeautifulSoup

url = "https://petsbarn.com/store-locations/"
OUTPUT_CSV = "petsbarn_locations.csv"
ELFSIGHT_WIDGET = "e142083c-bdad-4e15-bf1d-256045885fa1"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

STATE_CODES = {"Texas": "TX", "New Mexico": "NM", "Arizona": "AZ", "Oklahoma": "OK"}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def fmt_time(t):
    try:
        return datetime.strptime(t, "%H:%M:%S").strftime("%I:%M %p").lstrip("0")
    except (TypeError, ValueError):
        return t or ""


# --------------------------------------------------------------------------
# Source 1: Randem API (captured through the real page)
# --------------------------------------------------------------------------
def fetch_randem():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:  # CI installs patchright (same API) for the location monitor
        from patchright.sync_api import sync_playwright

    is_loc = lambda r: ("randemretail.online/public/api/location" in r.url
                        and r.request.method == "POST")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        with page.expect_response(is_loc, timeout=90000) as info:
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
        data = info.value.json()
        browser.close()
    return data.get("allStores") or []


def format_randem_hours(op_hours):
    by_day = {}
    for d in op_hours or []:
        slots = d.get("operatingHours") or []
        by_day[d.get("day")] = ", ".join(
            f"{fmt_time(s.get('fromTime'))} - {fmt_time(s.get('toTime'))}" for s in slots
        ) or "Closed"
    return "; ".join(f"{day}: {by_day[day]}" for day in DAYS if day in by_day)


def randem_record(s):
    # street comes as "368, North Yarbrough Drive" -> "368 North Yarbrough Drive"
    street = re.sub(r"^(\d+[A-Za-z]?),\s*", r"\1 ", (s.get("street") or "").strip())
    state = s.get("state") or ""
    return {
        "Store Number": s.get("storeExternalId"),
        "Store Name": s.get("storeName"),
        "Address": street,
        "City": s.get("city"),
        "State": STATE_CODES.get(state, state),
        "Zip": s.get("zipCode"),
        "Country": "US" if (s.get("country") or "").startswith("United States") else s.get("country"),
        "Phone": format_phone(s.get("phone")),
        "Email": s.get("emailAddress", ""),
        "Latitude": s.get("latitude"),
        "Longitude": s.get("longitude"),
        "Hours": format_randem_hours(s.get("operatingHours")),
        "Time Zone": s.get("timezone", ""),
        "Pickup Allowed": "Yes" if s.get("pickupAllowed") else "No",
        "Shipping Allowed": "Yes" if s.get("shippingAllowed") else "No",
        "Enabled": "Yes" if s.get("isEnabled") else "No",
        "Source": "Randem store API",
    }


# --------------------------------------------------------------------------
# Source 2: Elfsight map widget (fallback)
# --------------------------------------------------------------------------
def fetch_elfsight():
    r = requests.get(
        "https://core.service.elfsight.com/p/boot/",
        params={"page": url, "w": ELFSIGHT_WIDGET}, headers=HEADERS, timeout=30,
    )
    r.raise_for_status()
    widget = r.json()["data"]["widgets"][ELFSIGHT_WIDGET]["data"]["settings"]
    return widget.get("markers") or []


def elfsight_record(m):
    addr = " ".join((m.get("infoAddress") or "").split())
    zm = re.search(r"\b(\d{5})\b\s*$", addr)
    lat = lng = None
    if m.get("coordinates") and "," in m["coordinates"]:
        lat, lng = (float(x) for x in m["coordinates"].split(",")[:2])
    lines = [l for l in BeautifulSoup(m.get("infoDescription") or "", "html.parser")
             .get_text("\n").split("\n") if l.strip() and "store hours" not in l.lower()]
    hours = "; ".join(f"{a} {b}" for a, b in zip(lines[::2], lines[1::2]))
    return {
        "Store Number": "",
        "Store Name": m.get("infoTitle"),
        "Address": addr,
        "City": "El Paso" if "El Paso" in addr else "San Antonio" if "San Antonio" in addr else "",
        "State": "TX",
        "Zip": zm.group(1) if zm else "",
        "Country": "US",
        "Phone": format_phone(m.get("infoPhone")),
        "Email": m.get("infoEmail", ""),
        "Latitude": lat,
        "Longitude": lng,
        "Hours": hours,
        "Time Zone": "",
        "Pickup Allowed": "",
        "Shipping Allowed": "",
        "Enabled": "",
        "Source": "Elfsight map widget",
    }


def scrape(allow_fallback=False):
    """Return every location as a DataFrame (used by the location monitor).

    The monitor uses allow_fallback=False: the Elfsight fallback has no store
    numbers, so its rows would not match the saved stores and would show up
    as false NEW/REMOVED changes. A failed capture fails the run instead."""
    try:
        stores = fetch_randem()
        # storeType 0 = the distribution warehouse, not a retail store
        records = [randem_record(s) for s in stores if s.get("storeType") != 0]
        print(f"Randem API: {len(stores)} locations ({len(stores) - len(records)} non-retail skipped)")
    except Exception as e:  # playwright missing / page changed -> fall back
        if not allow_fallback:
            raise
        print(f"Randem capture failed ({e}); falling back to Elfsight map data")
        records = [elfsight_record(m) for m in fetch_elfsight()]

    if not records:
        raise RuntimeError("No stores found - page layout may have changed")

    df = pd.DataFrame(records).drop_duplicates(subset=["Store Name", "Address"])
    df["_num"] = pd.to_numeric(df["Store Number"], errors="coerce")
    df = df.sort_values(["City", "_num", "Store Name"]).drop(columns="_num").reset_index(drop=True)
    return df


def main():
    df = scrape(allow_fallback=True)
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Number", "Store Name", "Address", "City", "Zip", "Phone", "Email"]].to_string())


if __name__ == "__main__":
    main()
