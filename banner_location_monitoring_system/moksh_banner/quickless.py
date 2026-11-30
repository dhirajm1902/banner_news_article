"""
Quicklee's (quicklees.com) - store locations scraper.

Small server-rendered site (CMS Max), no bot wall, so plain requests work.

    /locations              -> one card per store: name, address, phone and
                               icons for Car Wash / EV Charging
    /locations/<slug>       -> detail page with schema.org LocalBusiness JSON-LD:
                               address, lat/lng, phone, fax, weekly hours,
                               Google place id

The detail page's address is used when the two differ (it matches the
store's coordinates and Google listing); the card is the fallback.
"""
import json
import os
import re
import time
from html import unescape

import pandas as pd
import requests

SITE = "https://quicklees.com"
url = SITE + "/locations"
HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_CSV = os.path.join(HERE, "quicklees_locations.csv")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
}
PAUSE = 0.5
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
STATES = {"New York": "NY", "Pennsylvania": "PA"}


def get(page_url, tries=4):
    for attempt in range(tries):
        try:
            r = requests.get(page_url, headers=HEADERS, timeout=30)
            if r.status_code == 200:
                return r.text
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"failed: {page_url}")


def clean(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def split_city_line(line):
    """'Rochester, NY 14618' -> ('Rochester', 'NY', '14618')."""
    m = re.match(r"(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)", line or "")
    return m.groups() if m else (line, "", "")


# --------------------------------------------------------------------------- list page
def parse_cards(html):
    cards = []
    for block in re.split(r'(?=<div class="flex flex-col h-full rounded-2xl)', html)[1:]:
        link = re.search(r'href="(/locations/[^"]+)"', block)
        name = re.search(r"<h5[^>]*>(.*?)</h5>", block, re.S)
        addr = re.search(r"<address[^>]*>(.*?)</address>", block, re.S)
        if not (link and name and addr):
            continue
        lines = [clean(x) for x in re.split(r"<br\s*/?>", addr.group(1)) if clean(x)]
        phone = re.search(r'href="tel:([^"]+)"', block)
        city, state, zip_ = split_city_line(lines[-1] if lines else "")
        cards.append({
            "slug": link.group(1),
            "name": clean(name.group(1)),
            "street": " ".join(lines[:-1]),
            "city": city, "state": state, "zip": zip_,
            "phone": phone.group(1) if phone else "",
            "car_wash": "Car-Wash" in block,
            "ev": "ev-charging" in block.lower(),
        })
    return cards


# --------------------------------------------------------------------------- detail page
def parse_detail(html):
    biz = {}
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if data.get("@type") == "LocalBusiness":
            biz = data
            break
    addr = re.search(r"<address[^>]*>(.*?)</address>", html, re.S)
    lines = [clean(x) for x in re.split(r"<br\s*/?>", addr.group(1)) if clean(x)] if addr else []
    city, state, zip_ = split_city_line(lines[-1]) if lines else ("", "", "")
    return {
        "ld": biz,
        "street": " ".join(lines[:-1]),
        "city": city, "state": state, "zip": zip_,
    }


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else (phone or "")


def fmt_time(t):
    h, m = (int(x) for x in t.split(":")[:2])
    return f"{(h % 12) or 12}:{m:02d}{'AM' if h < 12 else 'PM'}"


def format_hours(specs):
    by_day = {}
    for s in specs or []:
        days = s.get("dayOfWeek")
        for d in days if isinstance(days, list) else [days]:
            d = (d or "").rsplit("/", 1)[-1]
            if s.get("opens") and s.get("closes"):
                by_day[d] = ("Open 24 Hours" if s["opens"] == "00:00" and s["closes"] in ("23:59", "24:00", "00:00")
                             else f"{fmt_time(s['opens'])}-{fmt_time(s['closes'])}")
    if not by_day:
        return ""
    if len(by_day) == 7 and len(set(by_day.values())) == 1:
        only = next(iter(by_day.values()))
        return only if only == "Open 24 Hours" else f"Mon-Sun: {only}"
    return "; ".join(f"{d[:3]}: {by_day.get(d, 'Closed')}" for d in DAYS)


def to_record(card, detail):
    ld = detail["ld"]
    la = ld.get("address") or {}
    geo = ld.get("geo") or {}
    hours = format_hours(ld.get("openingHoursSpecification"))
    return {
        "Store Name": ld.get("name") or card["name"],
        "Brand": "Quicklee's",
        "Store Type": "Travel Center" if "travel center" in card["name"].lower() else "Convenience Store",
        "Address": detail["street"] or la.get("streetAddress") or card["street"],
        "City": detail["city"] or la.get("addressLocality") or card["city"],
        "State": detail["state"] or STATES.get(la.get("addressRegion"), la.get("addressRegion")) or card["state"],
        "Zip": detail["zip"] or card["zip"],
        "Country": "US",
        "Phone": format_phone(ld.get("telephone") or card["phone"]),
        "Fax": format_phone(ld.get("faxNumber")),
        "Latitude": geo.get("latitude"),
        "Longitude": geo.get("longitude"),
        "Store Hours": hours,
        "24 Hours": "Yes" if hours == "Open 24 Hours" else "No",
        "Car Wash": "Yes" if card["car_wash"] else "No",
        "EV Charging": "Yes" if card["ev"] else "No",
        "Google Place ID": ld.get("@id"),
        "Store Page": SITE + card["slug"],
    }


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    cards = parse_cards(get(url))
    print(f"{len(cards)} locations on {url}")

    rows = []
    for i, card in enumerate(cards, 1):
        detail = parse_detail(get(SITE + card["slug"]))
        rows.append(to_record(card, detail))
        if detail["street"] and detail["street"] != card["street"]:
            print(f"  note: {card['name']}: list says '{card['street']}', page says '{detail['street']}'")
        print(f"  [{i}/{len(cards)}] {rows[-1]['Store Name']} - {rows[-1]['City']}, {rows[-1]['State']}")
        time.sleep(PAUSE)

    df = pd.DataFrame(rows).drop_duplicates(subset="Store Page")
    df = df.sort_values(["State", "City", "Store Name"]).reset_index(drop=True)
    return df


def main():
    start = time.time()
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV} in {time.time() - start:.0f}s")
    print(df[["Store Name", "Address", "City", "State", "Zip", "Phone", "Store Hours",
              "Car Wash", "EV Charging"]].to_string())


if __name__ == "__main__":
    main()
