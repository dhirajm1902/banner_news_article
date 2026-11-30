"""
RaceWay / RaceTrac - store locations scraper (racewaystores.com).

The locator page (/locations) loads its stores with one jQuery call
(see /assets/js/app.js -> getAllLocations):

    /api/locations.php?brands=<all|raceway|racetrac>&highflow=<false|true>

brands=all returns every RaceWay + RaceTrac store (~859) with store id,
name, address, phone, lat/lng, 24h flag, hours, building type, fuel grades
and high-flow diesel flag - so no paging or browser is needed.
highflow=true only narrows the list to high-flow diesel stores, which the
hasHighFlow field already tells us.

Notes:
  * "availableAmenities" are bare ids; the site only names the ones that are
    fuel grades (via fuelPrices), so only fuel types are kept.
  * ADR2 is "N/A" or a stray locality name, never a suite/unit, so it is dropped.
  * Fuel prices change constantly and are not kept.
"""
import os
import re
import time

import pandas as pd
import requests

SITE = "https://www.racewaystores.com"
url = SITE + "/locations"
API = SITE + "/api/locations.php"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "raceway_locations.csv")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": url,
}
STATES = {
    "Alabama": "AL", "Arkansas": "AR", "Florida": "FL", "Georgia": "GA", "Indiana": "IN",
    "Kentucky": "KY", "Louisiana": "LA", "Mississippi": "MS", "North Carolina": "NC",
    "Ohio": "OH", "South Carolina": "SC", "Tennessee": "TN", "Texas": "TX", "Virginia": "VA",
    "West Virginia": "WV", "Missouri": "MO", "Oklahoma": "OK", "Illinois": "IL",
    "Maryland": "MD", "Pennsylvania": "PA", "Delaware": "DE",
}


def fetch_locations(tries=4):
    for attempt in range(tries):
        try:
            r = requests.get(API, params={"brands": "all", "highflow": "false"},
                             headers=HEADERS, timeout=120)
            r.raise_for_status()
            data = r.json()
            if data:
                return data
        except (requests.RequestException, ValueError) as e:
            print(f"  attempt {attempt + 1} failed: {e}")
        time.sleep(3 * (attempt + 1))
    raise RuntimeError("could not fetch RaceWay locations")


def format_hours(loc):
    hours = (loc.get("workingHours") or "").strip()
    if loc.get("OPEN24H") or hours.lower() in ("24 hours", "24/7"):
        return "Open 24 Hours"
    return f"Mon-Sun: {hours}" if hours else ""


def to_record(loc):
    fuels = [f.get("DisplayName") for f in sorted(loc.get("fuelPrices") or [],
                                                   key=lambda f: f.get("ItemOrder") or 0)
             if f.get("DisplayName")]
    fuel_l = " ".join(fuels).lower()
    hours = format_hours(loc)
    yn = lambda cond: "Yes" if cond else "No"  # noqa: E731
    state = loc.get("ST") or ""
    return {
        "Store Number": loc.get("SID"),
        "Store Name": loc.get("SN"),
        "Brand": loc.get("brand"),
        "Building Type": loc.get("buildingType"),
        "Address": loc.get("ADR"),
        "City": loc.get("CTY"),
        "State": STATES.get(state, state),
        "Zip": loc.get("Z"),
        "Country": "US",
        "Phone": loc.get("PHONE") if len(re.sub(r"\D", "", loc.get("PHONE") or "")) >= 10 else "",
        "Latitude": loc.get("LAT"),
        "Longitude": loc.get("LON"),
        "Time Zone": loc.get("timeZone"),
        "Store Hours": hours,
        "24 Hours": yn(hours == "Open 24 Hours"),
        "Diesel": yn("diesel" in fuel_l),
        "High Flow Diesel": yn(loc.get("hasHighFlow")),
        "E85": yn("e85" in fuel_l),
        "Ethanol Free": yn("ethanol free" in fuel_l),
        "Bulk DEF": yn("def" in fuel_l),
        "Truck Parking Reservation": yn(loc.get("reserveTruckingParking")),
        "Online Ordering": loc.get("onlineOrderingUrl") or "",
        "Fuel Types": "; ".join(fuels),
        "Directions": f"https://maps.google.com/maps?daddr={loc.get('LAT')},{loc.get('LON')}",
    }


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    print("Fetching all RaceWay / RaceTrac locations...")
    locations = fetch_locations()

    df = pd.DataFrame([to_record(x) for x in locations]).drop_duplicates(subset="Store Number")
    df = df.sort_values(["Brand", "State", "City", "Store Number"]).reset_index(drop=True)
    return df


def main():
    start = time.time()
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df["Brand"].value_counts().to_string())
    print(df["State"].value_counts().to_string())
    print(df[["Store Number", "Brand", "Store Name", "City", "State", "Phone", "Store Hours"]].head(10).to_string())


if __name__ == "__main__":
    main()
