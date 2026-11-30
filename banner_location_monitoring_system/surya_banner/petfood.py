"""
Pet Food Express - store locations scraper (Playwright).

https://www.petfood.express/stores/ renders its store list with JavaScript;
the data comes from the site's own API, which only answers the page itself.
So we open the page in a real (headless) browser and capture what it loads:

  1. GET  apis.petfood.express/bigcommerce/store/map/
         -> JSON list of every store: number, name, address, city, zip,
            lat/lng, phone, closesAt (today), storeServices (service IDs),
            hasDogTraining, hasAdoptionCenter
  2. POST apis.petfood.express/bigcommerce/store/details/{storeNumber}
         -> HTML fragment with weekly hours, location note, vet clinic times,
            pet wash, dog training partners, events.
     Triggered for each store by the page's own "Events and details" handler
     (StoreLocator.scrollToDiv), exactly like clicking it.

Requires: pip install playwright && playwright install chromium
"""
import re
import time

import pandas as pd
from bs4 import BeautifulSoup
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    MAIN_WORLD = {}
except ImportError:  # CI installs patchright (same API) for the location monitor
    from patchright.sync_api import sync_playwright, TimeoutError as PWTimeout
    # patchright runs evaluate() in an isolated world by default, where the
    # page's own globals (StoreLocator) don't exist - ask for the page's world.
    MAIN_WORLD = {"isolated_context": False}

url = "https://www.petfood.express/stores/"
OUTPUT_CSV = "petfood_express_locations.csv"
DELAY = 0.5  # seconds between store-detail requests (be polite)

# service IDs used by the page's filter checkboxes (pfe-filterOptions-*)
SERVICE_IDS = {7: "Pet Wash", 11: "Oxy Wash", 8: "Dog Training"}

H3_MARK = "␞H3␞"


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def clean(text):
    return " ".join((text or "").split())


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_details(html):
    """Split the details HTML into {section heading: [lines]}."""
    # turn <br> into newlines *before* parsing: html.parser can nest content
    # inside a stray <br>, and replacing that tag would drop the content
    html = re.sub(r"<br\s*/?>", "\n", html or "", flags=re.I)
    soup = BeautifulSoup(html, "html.parser")
    for img in soup.find_all("img"):
        img.decompose()
    for h3 in soup.find_all("h3"):
        h3.replace_with(f"\n{H3_MARK}{clean(h3.get_text(' '))}\n")
    text = soup.get_text("\n")

    sections = {}
    for chunk in text.split(H3_MARK)[1:]:
        lines = [clean(l) for l in chunk.split("\n") if clean(l)]
        if lines:
            sections[lines[0].rstrip(":")] = lines[1:]
    return sections


def section(sections, *keywords):
    for name, lines in sections.items():
        if any(k in name.lower() for k in keywords):
            return name, lines
    return None, []


def collect(headless=True):
    """Open the stores page and return (stores_json, {storeNumber: details_html})."""
    details = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()

        is_map = lambda r: "/bigcommerce/store/map" in r.url and r.request.method == "GET"
        with page.expect_response(is_map, timeout=90000) as info:
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
        stores = info.value.json()
        page.wait_for_selector("#listPanel .facilityInfo", timeout=60000)
        print(f"Store list loaded: {len(stores)} stores - fetching details...")

        for i, s in enumerate(stores, 1):
            num = str(s["storeNumber"])
            is_detail = (lambda n: lambda r: f"/store/details/{n}" in r.url
                         and r.request.method == "POST")(num)
            for attempt in range(3):
                try:
                    with page.expect_response(is_detail, timeout=30000) as info:
                        page.evaluate("n => StoreLocator.scrollToDiv('#storeDetails', n)", num, **MAIN_WORLD)
                    details[num] = info.value.text()
                    break
                except PWTimeout:
                    print(f"  timeout on store {num} (attempt {attempt + 1})")
            print(f"  [{i}/{len(stores)}] {s.get('storeName')}")
            time.sleep(DELAY)
        browser.close()
    return stores, details


def build_record(s, html):
    sec = parse_details(html)
    service_ids = set(s.get("storeServices") or [])

    # header block: name, street, "City, ST zip", optional location note, phone
    _, head = next(iter(sec.items()), (None, []))
    city_line = next((l for l in head if re.search(r",\s*[A-Z]{2}\s+\d{5}", l)), "")
    m = re.search(r",\s*([A-Z]{2})\s+(\d{5})", city_line)
    state = m.group(1) if m else "CA"
    note = ""
    if city_line in head:
        idx = head.index(city_line) + 1
        if idx < len(head) and not head[idx].startswith("p:"):
            note = head[idx]

    _, hours = section(sec, "hours")
    vet_name, vet = section(sec, "veterinary", "vet clinic")
    vet_times = [l for l in vet if re.search(r"\b(from|AM|PM)\b", l) and "cancellation" not in l.lower()
                 and "questions?" not in l.lower()]
    wash_name, _ = section(sec, "pet wash")
    oxy_name, _ = section(sec, "oxy")
    train_name, train_lines = section(sec, "training")
    # real trainer entries look like "SF Dog Pack (Dog Training)"; some stores only
    # show a "use this form to get in touch" blurb under the heading
    trainers = [re.sub(r"\s*\((dog )?training\)\s*$", "", l, flags=re.I)
                for l in train_lines if re.search(r"\((dog )?training\)\s*$", l, re.I)]
    adopt_name, adopt = section(sec, "adoption")
    _, events = section(sec, "events")
    known = {n for n in (vet_name, wash_name, oxy_name, train_name, adopt_name) if n}
    other = [n for n in sec if n not in known and not re.search(r"hours|events", n, re.I)][1:]

    yn = lambda b: "Yes" if b else "No"
    return {
        "Store Number": s.get("storeNumber"),
        "Store Name": "Pet Food Express " + clean(s.get("storeName")),
        "Address": clean(s.get("storeAddress")),
        "City": clean(s.get("storeCity")),
        "State": state,
        "Zip": s.get("storeZip"),
        "Country": "US",
        "Phone": format_phone(s.get("storePhone")),
        "Latitude": to_float(s.get("latitude")),
        "Longitude": to_float(s.get("longitude")),
        "Location Note": note,
        "Hours": "; ".join(hours),
        "Closes Today": s.get("closesAt") or "",
        "Vet Clinic": yn(vet_name),
        "Vet Clinic Hours": "; ".join(vet_times),
        "Pet Wash": yn(wash_name or 7 in service_ids),
        "Oxy Wash": yn(oxy_name or 11 in service_ids),
        "Dog Training": yn(trainers or 8 in service_ids or s.get("hasDogTraining")),
        "Dog Trainers": "; ".join(trainers),
        "Cat Adoption Center": yn(adopt_name or s.get("hasAdoptionCenter")),
        "Other Services": "; ".join(other),
        "Pickup Enabled": yn(s.get("isPickupEnabled")),
        "Upcoming Events": sum(1 for l in events if re.search(r"\b20\d\d\b", l)),
        "Details Found": yn(bool(sec)),
    }


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    stores, details = collect(headless=True)
    if not stores:
        raise RuntimeError("No stores captured - page layout may have changed")

    records = [build_record(s, details.get(str(s["storeNumber"]), "")) for s in stores]
    df = pd.DataFrame(records).drop_duplicates(subset="Store Number")
    df = df.sort_values(["State", "City", "Store Name"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nScraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "City", "Zip", "Phone", "Vet Clinic", "Pet Wash",
              "Oxy Wash", "Dog Training", "Cat Adoption Center", "Details Found"]].to_string())


if __name__ == "__main__":
    main()
