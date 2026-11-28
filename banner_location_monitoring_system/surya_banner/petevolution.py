"""
Pet Evolution - store locations scraper.

Note: shop.petevolution.com/pages/store-locations (Shopify) is behind a
Cloudflare bot check (403 for scripts), so we use the company's main site
https://www.petevolution.com/pet-store-locations/ (WordPress), which lists the
same stores in static HTML:

  * li.locationcols  - one card per store, grouped under state headings:
        data-lat / data-lon / data-is-close, span.h3 = store name,
        schema.org PostalAddress spans (street, city, state, zip),
        telephone, email (Cloudflare-obfuscated -> decoded below)
  * div.acf-map div.marker - map pins with the store website link.
    The map also has a few pins that are not in the visible list
    (e.g. a "Testing Purpose" dummy); those are ignored.
"""
import re

import requests
from bs4 import BeautifulSoup
import pandas as pd

url = "https://www.petevolution.com/pet-store-locations/"
OUTPUT_CSV = "petevolution_locations.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def decode_cf_email(encoded):
    """Decode Cloudflare email protection (hex string, first byte is XOR key)."""
    if not encoded:
        return ""
    key = int(encoded[:2], 16)
    return "".join(chr(int(encoded[i:i + 2], 16) ^ key) for i in range(2, len(encoded), 2))


def text(tag):
    return " ".join(tag.get_text(" ").split()) if tag else ""


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def map_links(soup):
    """phone digits -> store website, from the map pins."""
    links = {}
    for m in soup.select("div.acf-map div.marker"):
        phone = re.sub(r"\D", "", text(m.select_one(".locPhone")))
        a = m.select_one(".marker-btn a[href]")
        if phone and a:
            links.setdefault(phone, a["href"])
    return links


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    links = map_links(soup)

    records = []
    for li in soup.select("li.locationcols"):
        addr = li.select_one('[itemtype$="PostalAddress"]')
        if addr is None:
            continue
        prop = lambda name: text(li.select_one(f'[itemprop="{name}"]'))
        phone_raw = prop("telephone")

        email_tag = li.select_one("[data-cfemail]")
        email = decode_cf_email(email_tag["data-cfemail"]) if email_tag else prop("email")

        state_cls = next((c for c in li.get("class", []) if c.startswith("location-state-")), "")
        records.append({
            "Store Name": "Pet Evolution " + text(li.select_one(".h3")),
            "Address": prop("streetAddress"),
            "City": prop("addressLocality"),
            "State": prop("addressRegion") or state_cls.replace("location-state-", ""),
            "Zip": prop("postalCode"),
            "Country": "US",
            "Phone": format_phone(phone_raw),
            "Email": email,
            "Latitude": to_float(li.get("data-lat")),
            "Longitude": to_float(li.get("data-lon")),
            "Status": "Closed" if (li.get("data-is-close") or "").strip() else "Open",
            "Store Page": links.get(re.sub(r"\D", "", phone_raw), ""),
        })

    if not records:
        raise RuntimeError("No stores found - page layout may have changed")

    df = pd.DataFrame(records).drop_duplicates(subset=["Address", "Zip"])
    df = df.sort_values(["State", "City"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "City", "State", "Zip", "Phone", "Email", "Latitude", "Status"]].to_string())


if __name__ == "__main__":
    main()
