"""
Love's Travel Stops - store locations scraper.

loves.com is a Next.js (Sitecore) site. The location search results page
(/location-and-fuel-price-search/locationsearchresults?state=All&city=All&highway=All)
loads its stores by POSTing its filters to /api/fetch_stores. With every filter
set to "All" that one call returns every location (~734) with address, phone,
coordinates, highway/exit, store type, amenities, truck services, restaurants
and food concepts - so no paging or browser is needed.

Fuel prices are loaded separately and change constantly, so they are not kept.
"""
import os
import time

import pandas as pd
import requests

SITE = "https://www.loves.com"
url = SITE + "/location-and-fuel-price-search/locationsearchresults?state=All&city=All&highway=All"
API = SITE + "/api/fetch_stores"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "loves_locations.csv")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
    "Content-Type": "application/json;charset=utf-8",
    "Origin": SITE,
    "Referer": url,
}
PAYLOAD = {
    "facilityNumber": None, "StoreTypes": [], "Amenities": [], "Restaurants": [],
    "FoodConcepts": [], "State": "All", "City": "All", "Highway": "All", "Bounds": None,
}


def fetch_stores(tries=4):
    for attempt in range(tries):
        try:
            r = requests.post(API, json=PAYLOAD, headers=HEADERS, timeout=120)
            r.raise_for_status()
            return r.json()["stores"]
        except (requests.RequestException, ValueError, KeyError) as e:
            print(f"  attempt {attempt + 1} failed: {e}")
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("could not fetch Love's stores")


def enabled(items):
    return [a["fieldName"] for a in items or []
            if str(a.get("fieldValue", "true")).lower() == "true" and a.get("fieldName")]


def by_section(fields, section):
    items = (fields.get("amenities") or []) + (fields.get("additionalAmenities") or [])
    return [a for a in items if a.get("section") == section]


def to_record(s):
    f = s.get("mappedCustomFields") or {}
    amenities = enabled(by_section(f, "Select Amenities"))
    truck = enabled(by_section(f, "Select Truck Services"))
    extra = enabled(by_section(f, "Amenities"))
    all_names = {n.lower() for n in amenities + truck + extra}
    restaurants = list(dict.fromkeys(r["restaurantName"] for r in f.get("restaurants") or []
                                     if r.get("restaurantName")))
    yn = lambda cond: "Yes" if cond else "No"  # noqa: E731
    address = ", ".join(p for p in (s.get("address1"), s.get("address2")) if p)
    return {
        "Store Number": s.get("number"),
        "Store Name": f"Love's {s.get('facilitySubtypeName') or ''} - {s.get('preferredName') or s.get('city')}".replace("  ", " "),
        "Brand": "Speedco" if s.get("isSpeedco") else "Love's",
        "Store Type": s.get("facilitySubtypeName"),
        "Address": address,
        "City": s.get("city"),
        "State": s.get("state"),
        "Zip": s.get("zip"),
        "Country": "US",
        "Phone": s.get("phoneNumber"),
        "Latitude": s.get("latitude"),
        "Longitude": s.get("longitude"),
        "Highway": s.get("highway"),
        "Exit": s.get("exitNumber"),
        "24 Hours": yn("open 24-hours" in all_names),
        "Truck Parking": yn("truck parking" in all_names),
        "CNG": yn(any("cng" in n for n in all_names) or s.get("isTravelStopWithCNG")),
        "EV Charging": yn(any(n.startswith("ev ") for n in all_names)),
        "Truck Service": yn(bool(truck) or s.get("isSpeedco")),
        "Amenities": "; ".join(amenities),
        "Truck Services": "; ".join(truck),
        "Other Amenities": "; ".join(extra),
        "Restaurants": "; ".join(restaurants),
        "Food Concepts": "; ".join(enabled(f.get("foodConcepts"))),
        "Store Page": f"{SITE}/locations/{s.get('number')}",
    }


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    print("Fetching all Love's locations...")
    stores = fetch_stores()

    df = pd.DataFrame([to_record(s) for s in stores]).drop_duplicates(subset="Store Number")
    df = df.sort_values(["State", "City", "Store Number"]).reset_index(drop=True)
    return df


def main():
    start = time.time()
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["Store Type"].value_counts().to_string())
    print(df["State"].value_counts().head(15).to_string())
    print(df[["Store Number", "Store Type", "City", "State", "Phone", "Highway", "Exit"]].head(10).to_string())


if __name__ == "__main__":
    main()
