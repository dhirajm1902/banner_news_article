"""
Pet Planet (Canada) - store locations scraper.

https://petplanet.ca/pages/store-locator is a Shopify page that embeds every
store as JSON in <script type="application/json" id="store-locations-data">:
    id, name, fullAddress, phone, workingHours{monday..sunday}, latitude, longitude
The visible cards (div.lp-store-card) add the store handle (for the details
link) and service tags such as "Grooming".

fullAddress comes in many formats, e.g.
    "Unit 501, 3 Stonegate Drive NW, Airdrie, AB, Canada, T4B 0N2"
    "1160 Railway Avenue, Unit 116, Canmore Alberta, Canada"
    "16961 127 St NW,\nEdmonton, AB  T6V 0T1\nCanada"
so parse_address() splits it into street / city / province / postal code.
"""
import json
import re

import requests
from bs4 import BeautifulSoup
import pandas as pd

url = "https://petplanet.ca/pages/store-locator"
BASE = "https://petplanet.ca"
OUTPUT_CSV = "petplanet_locations.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

PROVINCES = {
    "Alberta": "AB", "British Columbia": "BC", "Saskatchewan": "SK", "Manitoba": "MB",
    "Ontario": "ON", "Quebec": "QC", "New Brunswick": "NB", "Nova Scotia": "NS",
    "Prince Edward Island": "PE", "Newfoundland and Labrador": "NL",
    "Yukon": "YT", "Northwest Territories": "NT", "Nunavut": "NU",
}
CODES = set(PROVINCES.values())
POSTAL_RE = re.compile(r"\b([A-Z]\d[A-Z])\s*(\d[A-Z]\d)\b", re.I)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def parse_address(full):
    """Return (street, city, province_code, postal_code)."""
    text = re.sub(r"\s*\n\s*", ", ", (full or "").strip())
    text = re.sub(r",?\s*\bCanada\b", "", text)

    postal = ""
    m = POSTAL_RE.search(text)
    if m:
        postal = f"{m.group(1)} {m.group(2)}".upper()
        text = text[:m.start()] + text[m.end():]

    parts = [p.strip() for p in text.split(",") if p.strip()]
    province = city = ""

    # trailing "AB" / "Calgary AB" style province code
    if parts:
        m = re.match(r"^(.*?)\s*\b([A-Z]{2})$", parts[-1])
        if m and m.group(2) in CODES:
            province = m.group(2)
            if m.group(1):
                parts[-1] = m.group(1)
            else:
                parts.pop()
            city = parts.pop() if parts else ""

    # trailing "Canmore Alberta" style full province name
    if not province and parts:
        for name, code in PROVINCES.items():
            if parts[-1].endswith(name):
                province = code
                city = parts.pop()[: -len(name)].strip()
                break

    return ", ".join(parts), city, province, postal


def format_hours(hours):
    if not isinstance(hours, dict):
        return ""
    clean = lambda v: re.sub(r"\s*[–—-]\s*", " - ", " ".join(str(v).split()))
    return "; ".join(f"{d.title()}: {clean(hours[d])}" for d in DAYS if hours.get(d))


def has_tag(tags, keyword):
    return "Yes" if any(keyword in t.lower() for t in tags) else "No"


def card_info(soup):
    """store name -> {handle, tags} from the visible store cards."""
    info = {}
    for card in soup.select("div.lp-store-card"):
        name_tag = card.select_one(".lp-store-card__name")
        if not name_tag:
            continue
        info[" ".join(name_tag.get_text(" ").split())] = {
            "handle": card.get("data-store-handle", ""),
            "tags": [" ".join(t.get_text(" ").split()) for t in card.select(".lp-store-tag")],
        }
    return info


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    data_tag = soup.find("script", id="store-locations-data")
    if data_tag is None:
        raise RuntimeError("store-locations-data not found - page layout may have changed")
    stores = json.loads(data_tag.string)
    cards = card_info(soup)

    records = []
    for s in stores:
        name = " ".join((s.get("name") or "").split())
        street, city, province, postal = parse_address(s.get("fullAddress"))
        card = cards.get(name, {})
        tags = card.get("tags", [])
        handle = card.get("handle", "")
        records.append({
            "Store ID": s.get("id"),
            "Store Name": "Pet Planet " + name,
            "Address": street,
            "City": city,
            "Province": province,
            "Postal Code": postal,
            "Country": "CA",
            "Phone": format_phone(s.get("phone")),
            "Latitude": s.get("latitude"),
            "Longitude": s.get("longitude"),
            "Hours": format_hours(s.get("workingHours")),
            "Grooming": has_tag(tags, "groom"),
            "Self-Wash": has_tag(tags, "wash"),
            "Daycare": has_tag(tags, "daycare"),
            "Boarding": has_tag(tags, "boarding"),
            "Tags": "; ".join(tags),
            "Full Address (raw)": " ".join((s.get("fullAddress") or "").split()),
            "Store Page": f"{BASE}/pages/store-information?view=s-info&store={handle}" if handle else "",
        })

    if not records:
        raise RuntimeError("No stores parsed")

    # note: the site reuses some IDs for different stores, so dedupe on name + address
    df = pd.DataFrame(records).drop_duplicates(subset=["Store Name", "Full Address (raw)"])
    df = df.sort_values(["Province", "City", "Store Name"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "Address", "City", "Province", "Postal Code", "Phone", "Grooming", "Self-Wash"]].to_string())


if __name__ == "__main__":
    main()
