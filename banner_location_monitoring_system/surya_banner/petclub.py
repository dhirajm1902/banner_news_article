"""
Pet Club - store locations scraper.

The locations page (https://www.petclubstores.com/locations-1) is a static
Squarespace page. Each store is a text block (div.sqs-html-content) whose first
paragraph holds:
    <a href="/store-slug"><strong>CITY</strong></a><br>
    <a href="google maps url">street<br>City, ST zip</a><br>
    phone
and the following paragraphs list services (Vet Clinic, Self-Service Pet Wash)
as <strong>Title</strong><br>line<br>line...
Latitude/longitude are taken from the Google Maps link (!3d..!4d.. or @lat,lng).
"""
import re
from urllib.parse import urljoin, unquote

import requests
from bs4 import BeautifulSoup
import pandas as pd

url = "https://www.petclubstores.com/locations-1"
BASE = "https://www.petclubstores.com"
OUTPUT_CSV = "petclub_locations.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

CITY_STATE_ZIP = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)$")
PHONE_RE = re.compile(r"\(?\d{3}\)?[\s.-]*\d{3}[\s.-]*\d{4}")


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def lines_of(tag):
    """Split a tag's text on <br> into clean, non-empty lines."""
    text = tag.get_text("\n")
    return [" ".join(line.split()) for line in text.split("\n") if line.strip()]


def coords_from_maps(href):
    href = unquote(href or "")
    m = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", href)
    if not m:
        m = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", href)
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)


def parse_services(paragraphs):
    """Return {service title: 'line; line'} from service paragraphs."""
    services = {}
    for p in paragraphs:
        strong = p.find("strong")
        if not strong:
            continue
        title = " ".join(strong.get_text(" ").split())
        lines = lines_of(p)
        if lines and lines[0] == title:
            lines = lines[1:]
        services[title] = "; ".join(lines)
    return services


MAPS_HREF = re.compile(r"google\.[^/]+/maps|maps\.app\.goo\.gl|goo\.gl/maps")


def resolve_coords(hrefs, session):
    """Try each maps link; follow short links (maps.app.goo.gl) to get lat/lng."""
    for href in hrefs:
        lat, lng = coords_from_maps(href)
        if lat is not None:
            return lat, lng
    for href in hrefs:
        if "goo.gl" in href:
            try:
                r = session.get(href, headers=HEADERS, timeout=20, allow_redirects=True)
                lat, lng = coords_from_maps(r.url)
                if lat is None:
                    lat, lng = coords_from_maps(r.text[:200000])
                if lat is not None:
                    return lat, lng
            except requests.RequestException:
                pass
    return None, None


def parse_store(block, session):
    paragraphs = block.find_all("p")
    if not paragraphs:
        return None
    head = paragraphs[0]
    name_tag = head.find("strong")
    lines = lines_of(head)
    # head lines: NAME, street..., "City, ST zip", phone
    csz_idx = next((i for i, l in enumerate(lines) if CITY_STATE_ZIP.match(l)), None)
    if not name_tag or csz_idx is None or csz_idx < 2:
        return None

    name = " ".join(name_tag.get_text(" ").split())
    name_link = name_tag.find_parent("a")
    m = CITY_STATE_ZIP.match(lines[csz_idx])
    city, state, zip_code = m.group("city"), m.group("state"), m.group("zip")
    street = ", ".join(lines[1:csz_idx])
    phone_match = PHONE_RE.search(" ".join(lines[csz_idx + 1:]))

    services = parse_services(paragraphs[1:])
    vet = services.get("Vet Clinic", "")
    wash = next((v for k, v in services.items() if "wash" in k.lower()), "")

    # "MAP IT" button is the next button block right after this text block
    map_it = ""
    btn = block.find_next("a", string=re.compile(r"map it", re.I))
    next_store = block.find_next("div", class_="sqs-html-content")
    if btn and (next_store is None or btn in next_store.find_all_previous("a")):
        map_it = btn.get("href", "")

    maps_hrefs = [a["href"] for a in head.find_all("a", href=MAPS_HREF)]
    if map_it:
        maps_hrefs.append(map_it)
    lat, lng = resolve_coords(maps_hrefs, session)

    return {
        "Store Name": "Pet Club " + name.title(),
        "Address": street,
        "City": city,
        "State": state,
        "Zip": zip_code,
        "Country": "US",
        "Phone": format_phone(phone_match.group(0)) if phone_match else "",
        "Latitude": lat,
        "Longitude": lng,
        "Vet Clinic": "No" if not vet or "not available" in vet.lower() else "Yes",
        "Vet Clinic Hours": "" if "not available" in vet.lower() else vet,
        "Self-Service Pet Wash": "Yes" if wash else "No",
        "Pet Wash Hours": wash,
        "Other Services": "; ".join(
            f"{k}: {v}" for k, v in services.items()
            if k != "Vet Clinic" and "wash" not in k.lower()
        ),
        "Store Page": urljoin(BASE, name_link["href"]) if name_link else "",
        "Map Link": map_it or (maps_hrefs[0] if maps_hrefs else ""),
    }


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    session = requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    records = []
    for block in soup.select("div.sqs-html-content"):
        rec = parse_store(block, session)
        if rec:
            records.append(rec)

    if not records:
        raise RuntimeError("No stores found - page layout may have changed")

    df = pd.DataFrame(records).drop_duplicates(subset=["Address", "City"])
    df = df.sort_values(["State", "City"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "Address", "City", "Zip", "Phone", "Vet Clinic Hours", "Pet Wash Hours"]].to_string())


if __name__ == "__main__":
    main()
