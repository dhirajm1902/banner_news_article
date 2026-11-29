"""
Pete & Mac's (Best Friends Pet Care) - locations scraper.

https://petemac.com/contact-us/ shows 6 location tabs (Avondale AZ, Gilbert AZ,
Lees Summit, Lenexa KS, Northland (KC) MO, Palatine IL) but only message forms.
The real details live on each location page, listed in
https://petemac.com/location-sitemap.xml  ->  /location/<slug>/
Each page has a "Contact This Location" block:
    Call Us / <phone>, Email Us / <email>, Business Hours / <lines>, Location / <address>
and a "Services Offered at ..." block.

Note: the site's JavaScript also contains a `locationData` array, but it is
placeholder data (e.g. "123 Pet Care Ave", 555 phone numbers) - not used.
Palatine, IL appears only as a contact-page tab (no location page), so it is
output with just city/state and a note.
"""
import os
import re
import sys
import time

import requests
from bs4 import BeautifulSoup
import pandas as pd

BASE = "https://petemac.com"
CONTACT_URL = f"{BASE}/contact-us/"
SITEMAP_URL = f"{BASE}/location-sitemap.xml"
OUTPUT_CSV = "petemac_locations.csv"

# A plain (non-browser) User-Agent: the site answers 429 to Python requests that
# claim to be Chrome (its bot rule spots the mismatch), but serves this one fine.
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StoreLocationMonitor/1.0)"}

ADDRESS_RE = re.compile(r"^(?P<street>.+?),\s*(?P<city>[^,]+?),?\s+(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})$")
SERVICE_NAMES = ["Pet Boarding", "Grooming", "Dog Daycare", "Training"]


def get(session, url, delay=2.0, retries=4):
    """GET with a polite pause; backs off on 429 (the site rate-limits quickly)."""
    for attempt in range(retries):
        time.sleep(delay * (attempt + 1))
        r = session.get(url, headers=HEADERS, timeout=30)
        if r.status_code == 429:
            wait = int(r.headers.get("Retry-After", 0) or 0) or 15 * (attempt + 1)
            print(f"  rate-limited on {url} - waiting {wait}s")
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r.text
    r.raise_for_status()


def page_lines(html):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "svg", "noscript"]):
        t.decompose()
    return soup, [" ".join(l.split()) for l in soup.get_text("\n").split("\n") if l.strip()]


def value_after(lines, label, start=0):
    for i in range(start, len(lines) - 1):
        if lines[i].lower() == label.lower():
            return lines[i + 1], i + 1
    return "", -1


def format_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (phone or "").strip()


def parse_location(html, url):
    soup, lines = page_lines(html)
    # everything we need sits after the "Contact This Location" heading
    start = next((i for i, l in enumerate(lines) if l.lower() == "contact this location"), 0)

    phone, _ = value_after(lines, "Call Us", start)
    email, _ = value_after(lines, "Email Us", start)
    address, addr_i = value_after(lines, "Location", start)

    hours = []
    _, h_i = value_after(lines, "Business Hours", start)
    if h_i > 0:
        for l in lines[h_i:]:
            if l.lower() == "location" or not re.search(r"\d|closed", l, re.I):
                break
            hours.append(re.sub(r"\s*[–—]\s*", " - ", l))

    # clean site typos: "Kansas, City" -> "Kansas City"
    address = re.sub(r"\bKansas,\s*City\b", "Kansas City", address)
    street, city, state, zip_code = address, "", "", ""
    m = ADDRESS_RE.match(address)
    if m:
        street, city, state, zip_code = (m.group(k).strip() for k in ("street", "city", "state", "zip"))
        # drop a repeated ", City, ST" inside the street (e.g. "8809 Monrovia, Lenexa, KS")
        street = re.sub(r",\s*%s\s*,?\s*%s\s*,?$" % (re.escape(city), state), "", street).strip(" ,")

    title = soup.find("h1")
    name = " ".join(title.get_text(" ").split()) if title else ""
    if not name:
        name = (soup.title.get_text(" ").split(" - ")[0] if soup.title else "").strip()

    # services listed under "Services Offered at ..."
    svc_start = next((i for i, l in enumerate(lines) if l.lower().startswith("services offered")), None)
    svc_end = next((i for i, l in enumerate(lines) if l.lower().startswith("services & rates")), len(lines))
    offered = [l for l in lines[svc_start:svc_end] if l in SERVICE_NAMES] if svc_start is not None else []

    rec = {
        "Store Name": f"Pete & Mac's {name}".strip(),
        "Address": street,
        "City": city,
        "State": state,
        "Zip": zip_code,
        "Country": "US",
        "Phone": format_phone(phone),
        "Email": email,
        "Hours": "; ".join(hours),
    }
    for svc in SERVICE_NAMES:
        rec[svc] = "Yes" if svc in offered else "No"
    rec["Store Page"] = url
    rec["Note"] = ""
    return rec


def contact_tabs(html):
    """Location tab labels on the contact page, e.g. 'Palatine, IL'."""
    _, lines = page_lines(html)
    try:
        i = lines.index("General Inquiry")
    except ValueError:
        return []
    tabs = []
    for l in lines[i + 1:]:
        if not re.search(r",\s*[A-Z]{2}$", l):
            break
        tabs.append(l)
    return tabs


def norm(s):
    return re.sub(r"[^a-z]", "", s.lower().split(",")[0].replace("(kc)", ""))


def scrape(local_dir=None):
    """Return every location as a DataFrame (used by the location monitor).

    Live scrape, or (local_dir) parse saved pages: contact.html + location-<slug>.html."""
    if local_dir:
        import glob
        contact_html = open(os.path.join(local_dir, "contact.html"), encoding="utf-8").read()
        pages = []
        for path in sorted(glob.glob(os.path.join(local_dir, "location-*.html"))):
            slug = os.path.basename(path)[len("location-"):-len(".html")]
            pages.append((open(path, encoding="utf-8").read(), f"{BASE}/location/{slug}/"))
    else:
        session = requests.Session()
        loc_urls = re.findall(r"<loc>([^<]+/location/[^<]+)</loc>", get(session, SITEMAP_URL))
        contact_html = get(session, CONTACT_URL)
        if not loc_urls:  # fallback: links in the site navigation
            loc_urls = sorted(set(re.findall(r'href="(https://petemac\.com/location/[^"/]+/)"', contact_html)))
        pages = [(get(session, u), u) for u in loc_urls]

    records = [parse_location(html, u) for html, u in pages]

    # add contact-page locations that have no location page (e.g. Palatine, IL)
    have = {norm(r["City"]) for r in records} | {norm(r["Store Name"].replace("Pete & Mac's", ""))
                                                 for r in records}
    for tab in contact_tabs(contact_html):
        if norm(tab) not in have:
            city, state = [p.strip() for p in tab.rsplit(",", 1)]
            records.append({
                "Store Name": f"Pete & Mac's {tab}", "Address": "", "City": city, "State": state,
                "Zip": "", "Country": "US", "Phone": "", "Email": "", "Hours": "",
                **{svc: "" for svc in SERVICE_NAMES},
                "Store Page": "",
                "Note": "Listed on contact page only - no location page/details on site",
            })

    df = pd.DataFrame(records)
    df = df.sort_values(["State", "City"]).reset_index(drop=True)
    return df


def main(local_dir=None):
    df = scrape(local_dir)
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "Address", "City", "State", "Zip", "Phone", "Email", "Hours"]].to_string())


if __name__ == "__main__":
    # usage: python Pete.py              -> live scrape
    #        python Pete.py <saved_dir>  -> parse saved pages (if the site rate-limits you)
    main(sys.argv[1] if len(sys.argv) > 1 else None)
