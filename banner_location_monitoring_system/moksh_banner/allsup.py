"""
Allsup's (and sister brand Yesway) - store locations scraper (Playwright).

https://www.allsups.com/locations/ is behind SiteGround's browser check
(/.well-known/sgcaptcha/), so plain requests only get a redirect stub.
A normal browser passes it automatically, and the locator page then loads
every store from ONE static file:
    /wp-content/themes/allsups/locations/locations.json
    [{"id", "store", "acf": {address, city, state, phone, lat/lng, hours, amenities...}}]

We open the locator in Playwright and keep the locations.json response the
page itself downloads - one page load gets all stores.
"""
import html
import os
import re
import time

import pandas as pd
try:
    from playwright.sync_api import sync_playwright
except ImportError:  # GitHub Actions installs patchright (same API)
    from patchright.sync_api import sync_playwright

url = "https://www.allsups.com/locations/"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "allsups_locations.csv")

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

AMENITIES = {
    "twenty_four_hour": "24-Hour",
    "atm": "ATM",
    "amazon_locker": "Amazon Locker",
    "western_union": "Western Union",
    "money_orders": "Money Orders",
    "money_transfer": "Money Transfer",
    "coin_cloud": "Bitcoin ATM",
    "check_cash": "Check Cashing",
    "convenience_pay": "Convenience Pay",
    "ambest": "AMBEST",
    "fresh_food": "Fresh Food",
    "burrito": "Burritos",
    "internal_restaurant": "Restaurant",
    "alcohol": "Beer & Wine",
    "diesel_fuel": "Diesel",
    "def": "DEF",
    "e85_fuel": "E85",
    "e_free": "Ethanol-Free Fuel",
    "ev_charger": "EV Charger",
    "car_wash": "Car Wash",
    "primo_water": "Primo Water",
    "blue_rhino": "Blue Rhino Propane",
}


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(text or "")).replace("’", "'").strip()


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else clean(phone)


def format_hours(acf):
    hours = {d: clean(acf.get(d)) for d in DAYS}
    if not any(hours.values()):
        return ""
    if all(h in ("12:00AM-12:00AM", "12:00AM-11:59PM") for h in hours.values()):
        return "Open 24 Hours"
    if len(set(hours.values())) == 1:
        return f"Mon-Sun: {hours['monday']}"
    return "; ".join(f"{d[:3].title()}: {h or 'Closed'}" for d, h in hours.items())


def fetch_locations():
    """Open the locator like a normal visitor and keep the page's locations.json."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        print("Opening locator (SiteGround browser check)...")
        with page.expect_response(lambda r: "locations/locations.json" in r.url,
                                  timeout=90000) as info:
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
        data = info.value.json()
        browser.close()
    return data


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    locations = fetch_locations()

    records = []
    for loc in locations:
        acf = loc.get("acf") or {}
        amenities = [a for a in (acf.get("amenities") or []) if a]
        street = ", ".join(clean(acf.get(k)) for k in ("address_line_1", "address_line_2") if clean(acf.get(k)))
        records.append({
            "Store ID": loc.get("id"),
            "Store Number": acf.get("internal_store_code"),
            "Store Name": clean(loc.get("store")),
            "Brand": clean(acf.get("business_name")),
            "Address": street,
            "City": clean(acf.get("city")).title() if clean(acf.get("city")).islower() else clean(acf.get("city")),
            "State": acf.get("state"),
            "Zip": acf.get("postal_code"),
            "Country": acf.get("country"),
            "Phone": format_phone(acf.get("primary_phone")),
            "Latitude": acf.get("latitude"),
            "Longitude": acf.get("longitude"),
            "Hours": format_hours(acf),
            "Special Hours": clean(acf.get("special_hours")),
            "Status": "Coming Soon" if acf.get("coming_soon") else "Open",
            "24 Hours": "Yes" if "twenty_four_hour" in amenities else "No",
            "Diesel": "Yes" if "diesel_fuel" in amenities else "No",
            "Amenities": "; ".join(AMENITIES.get(a, a.replace("_", " ").title()) for a in amenities),
            "Category": clean(acf.get("primary_category")),
            "Store Page": url,
        })

    df = pd.DataFrame(records).drop_duplicates(subset="Store ID")
    df = df.sort_values(["State", "City", "Store Number"]).reset_index(drop=True)
    return df


def main():
    start = time.time()
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["Brand"].value_counts().to_string())
    print(df["State"].value_counts().to_string())
    print(df[["Store Name", "City", "State", "Phone", "Hours"]].head(10).to_string())


if __name__ == "__main__":
    main()
