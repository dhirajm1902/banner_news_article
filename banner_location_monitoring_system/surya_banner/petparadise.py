"""
Pet Paradise - resort locations scraper.

https://www.petparadise.com/locations is static HTML. Each resort is an
<li class="pp-loclist__card"> whose data-* attributes hold everything:
data-name, data-address, data-city, data-state, data-zip, data-lat, data-lng,
data-phone, data-fax, data-email, data-gmaps, data-vet, data-train, data-air,
data-vet-model. The "chips" list shows the service labels (e.g. vet clinic name).
"""
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
import pandas as pd

url = "https://www.petparadise.com/locations"
BASE = "https://www.petparadise.com"
OUTPUT_CSV = "petparadise_locations.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

VET_MODEL = {"local_partner": "Veterinary Partner", "newday": "NewDay Vet Clinic"}


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def yes_no(value):
    return "Yes" if str(value).strip() == "1" else "No"


def street_only(address, city):
    """'6260 Wall Triana Hwy., Madison, AL 35757' -> '6260 Wall Triana Hwy.'"""
    if city and f", {city}," in address:
        return address.split(f", {city},")[0].strip()
    return address.rsplit(",", 2)[0].strip()


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    records = []
    for card in soup.select("li.pp-loclist__card[data-name]"):
        g = lambda k: " ".join((card.get(f"data-{k}") or "").split())
        link = card.select_one(".pp-loclist__name a[href]") or card.select_one("a.pp-loclist__view[href]")
        chips = [" ".join(c.get_text(" ").split()) for c in card.select(".pp-loclist__chip")]
        vet_model = g("vet-model")
        records.append({
            "Store Name": "Pet Paradise " + g("name"),
            "Address": street_only(g("address"), g("city")),
            "City": g("city"),
            "State": g("state"),
            "Zip": g("zip"),
            "Country": "US",
            "Phone": format_phone(g("phone")),
            "Fax": format_phone(g("fax")),
            "SMS": format_phone(g("sms")),
            "Email": g("email"),
            "Latitude": to_float(g("lat")),
            "Longitude": to_float(g("lng")),
            "On-site Vet Clinic": yes_no(g("vet")),
            "Vet Model": VET_MODEL.get(vet_model, vet_model.replace("_", " ").title()),
            "Training": yes_no(g("train")),
            "Airport Location": yes_no(g("air")),
            "Services / Tags": "; ".join(chips),
            "Store Page": urljoin(BASE, link["href"]) if link else "",
            "Google Maps": g("gmaps"),
        })

    if not records:
        raise RuntimeError("No locations found - page layout may have changed")

    df = pd.DataFrame(records).drop_duplicates(subset=["Store Name", "Address"])
    df = df.sort_values(["State", "City"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "City", "State", "Phone", "Email", "On-site Vet Clinic",
              "Vet Model", "Training", "Airport Location"]].to_string())


if __name__ == "__main__":
    main()
