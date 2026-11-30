"""
Buc-ee's - store locations scraper.

https://buc-ees.com/locations/ is a static WordPress page with every store in
the HTML (no JavaScript needed):

    <div class="bucees-location">
        <div class="location-categories-title"><h4>#57 – Athens, AL</h4> Car Wash, DEF, ...</div>
        <div class="bucees-location-address"><strong>street<br/>City, State Zip</strong>
            <small><strong>Ethanol-Free:</strong> 90 and 93 Octane</small>
            <small><strong>Car Wash Hours:</strong> 7AM – 10PM</small></div>
        <div class="bucees-location-directions"><a href="google maps link">

The same page also has a JSON-LD "GasStation" block with one entry per store
that adds latitude/longitude and extra amenities (e.g. Tesla Supercharger).
Both are merged by store number.
(The JSON-LD opening hours are template values, so they are not used.)
"""
import html
import json
import os
import re

import pandas as pd
import requests
from bs4 import BeautifulSoup

url = "https://buc-ees.com/locations/"
OUTPUT_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bucees_locations.csv")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

STATE_ABBR = {
    "Alabama": "AL", "Arizona": "AZ", "Arkansas": "AR", "Colorado": "CO", "Florida": "FL",
    "Georgia": "GA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Mississippi": "MS",
    "Missouri": "MO", "North Carolina": "NC", "Ohio": "OH", "Oklahoma": "OK",
    "South Carolina": "SC", "Tennessee": "TN", "Texas": "TX", "Virginia": "VA",
    "Wisconsin": "WI", "Utah": "UT", "Indiana": "IN", "Illinois": "IL", "New Mexico": "NM",
    "Nevada": "NV", "Wyoming": "WY", "Iowa": "IA", "Nebraska": "NE", "Michigan": "MI",
    "Pennsylvania": "PA", "West Virginia": "WV", "Maryland": "MD", "California": "CA",
}
CITY_LINE = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Za-z .]+?)\s+(?P<zip>\d{5}(?:-\d{4})?)$")


def clean(text):
    text = html.unescape(text or "").replace("’", "'").replace("–", "-").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def store_number(name):
    m = re.match(r"#\s*(\d+)", clean(name))
    return m.group(1) if m else ""


def parse_jsonld(soup):
    """Return {store number: {lat, lng, amenities}} from the GasStation JSON-LD."""
    extra = {}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        for dep in data.get("department", []) if isinstance(data, dict) else []:
            geo = dep.get("geo") or {}
            extra[store_number(dep.get("name"))] = {
                "Latitude": geo.get("latitude", ""),
                "Longitude": geo.get("longitude", ""),
                "amenities": [clean(a.get("name")) for a in dep.get("amenityFeature") or []],
            }
    return extra


def parse_card(card):
    title = clean(card.select_one("h4").get_text()) if card.select_one("h4") else ""
    head = card.select_one(".location-categories-title")
    categories = clean(head.get_text(" ")).replace(title, "", 1).strip() if head else ""

    addr = card.select_one(".bucees-location-address")
    lines = [clean(x) for x in addr.strong.get_text("\n").split("\n")] if addr and addr.strong else []
    lines = [ln for ln in lines if ln]
    street = ", ".join(lines[:-1])
    m = CITY_LINE.match(lines[-1]) if lines else None
    state = clean(m.group("state")) if m else ""

    extras = {}
    for small in addr.select("small") if addr else []:
        label = small.strong.get_text() if small.strong else ""
        extras[clean(label).rstrip(":")] = clean(small.get_text()).replace(clean(label), "", 1).strip()

    link = card.select_one(".bucees-location-directions a[href]")
    name_city = re.sub(r"^#\s*\d+\s*-\s*", "", title)
    return {
        "Store Number": store_number(title),
        "Store Name": f"Buc-ee's {name_city}".strip(),
        "Address": street,
        "City": m.group("city") if m else "",
        "State": STATE_ABBR.get(state, state),
        "Zip": m.group("zip") if m else "",
        "Country": "US",
        "Categories": categories,
        "Car Wash": "Yes" if "Car Wash" in categories else "No",
        "Car Wash Hours": extras.get("Car Wash Hours", ""),
        "DEF": "Yes" if "DEF" in categories else "No",
        "Ethanol-Free Fuel": extras.get("Ethanol-Free", ""),
        "Directions": link["href"] if link else "",
    }


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    extra = parse_jsonld(soup)
    records = []
    for card in soup.select("div.bucees-location"):
        rec = parse_card(card)
        ex = extra.get(rec["Store Number"], {})
        amenities = ex.get("amenities", [])
        rec["Latitude"] = ex.get("Latitude", "")
        rec["Longitude"] = ex.get("Longitude", "")
        rec["Tesla Supercharger"] = "Yes" if any("Tesla" in a for a in amenities) else "No"
        rec["Amenities"] = "; ".join(amenities)
        records.append(rec)

    cols = ["Store Number", "Store Name", "Address", "City", "State", "Zip", "Country",
            "Latitude", "Longitude", "Categories", "Car Wash", "Car Wash Hours", "DEF",
            "Ethanol-Free Fuel", "Tesla Supercharger", "Amenities", "Directions"]
    df = pd.DataFrame(records).reindex(columns=cols)
    df = df.drop_duplicates(subset=["Store Number", "Address"])
    df = df.sort_values(["State", "City"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df["State"].value_counts().to_string())
    print(df[["Store Number", "Store Name", "City", "State", "Zip", "Latitude", "Car Wash"]].to_string())


if __name__ == "__main__":
    main()
