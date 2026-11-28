"""
Pet Depot - store locations scraper.

The locations page (https://petdepot.net/locations) is a React (TanStack) app.
The full store list is hard-coded in the main JS bundle (/assets/index-*.js)
as a JS object-literal array: {slug:`...`,name:`...`,address:`...`,lat:..,
lng:..,phone:`...`,hasGrooming:!0,...,hours:{store:{Monday:`...`},grooming:{...}}}.
That bundle has more than the HTML cards (coordinates, email, hours), so we
fetch the page, find the bundle URL, and parse every store object from it.
"""
import re
from urllib.parse import urljoin

import requests
import pandas as pd

url = "https://petdepot.net/locations"
BASE = "https://petdepot.net"
OUTPUT_CSV = "petdepot_locations.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# --------------------------------------------------------------------------
# Minimal parser for JS object literals as emitted by a minifier
# --------------------------------------------------------------------------
class JSLiteralParser:
    IDENT = re.compile(r"[A-Za-z_$][\w$]*")
    NUMBER = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")

    def __init__(self, text, pos):
        self.s = text
        self.i = pos

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n":
            self.i += 1

    def value(self):
        self.ws()
        c = self.s[self.i]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c in "`'\"":
            return self.string(c)
        if self.s.startswith("!0", self.i):
            self.i += 2
            return True
        if self.s.startswith("!1", self.i):
            self.i += 2
            return False
        m = self.NUMBER.match(self.s, self.i)
        if m:
            self.i = m.end()
            return float(m.group()) if any(ch in m.group() for ch in ".eE") else int(m.group())
        m = self.IDENT.match(self.s, self.i)
        if m:
            self.i = m.end()
            # skip member access / calls like foo.bar or fn(x) - value unknown
            while self.i < len(self.s) and self.s[self.i] in ".(":
                if self.s[self.i] == ".":
                    self.i += 1
                    m2 = self.IDENT.match(self.s, self.i)
                    self.i = m2.end() if m2 else self.i
                else:
                    self.skip_balanced("(", ")")
            return {"true": True, "false": False, "null": None}.get(m.group())
        raise ValueError(f"Unexpected char {c!r} at {self.i}")

    def skip_balanced(self, open_c, close_c):
        depth = 0
        while self.i < len(self.s):
            ch = self.s[self.i]
            if ch in "`'\"":
                self.string(ch)
                continue
            if ch == open_c:
                depth += 1
            elif ch == close_c:
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return
            self.i += 1

    def string(self, q):
        self.i += 1
        out = []
        while self.s[self.i] != q:
            if self.s[self.i] == "\\":
                nxt = self.s[self.i + 1]
                out.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
                self.i += 2
            else:
                out.append(self.s[self.i])
                self.i += 1
        self.i += 1
        return "".join(out)

    def key(self):
        self.ws()
        c = self.s[self.i]
        if c in "`'\"":
            return self.string(c)
        m = self.IDENT.match(self.s, self.i) or self.NUMBER.match(self.s, self.i)
        self.i = m.end()
        return m.group()

    def obj(self):
        self.i += 1
        out = {}
        while True:
            self.ws()
            if self.s[self.i] == "}":
                self.i += 1
                return out
            k = self.key()
            self.ws()
            if self.s[self.i] == ":":
                self.i += 1
                out[k] = self.value()
            else:  # shorthand {foo}
                out[k] = None
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1

    def arr(self):
        self.i += 1
        out = []
        while True:
            self.ws()
            if self.s[self.i] == "]":
                self.i += 1
                return out
            out.append(self.value())
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1


# --------------------------------------------------------------------------
def fetch_bundle(session):
    resp = session.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    srcs = re.findall(r'<script[^>]+src="([^"]*/assets/index-[^"]+\.js)"', resp.text)
    if not srcs:
        raise RuntimeError("Main JS bundle not found - page layout may have changed")
    js = session.get(urljoin(BASE, srcs[0]), headers=HEADERS, timeout=60)
    js.raise_for_status()
    return js.content.decode("utf-8")


def extract_stores(js):
    stores = []
    for m in re.finditer(r"\{slug:`[^`]*`,name:`[^`]*`,", js):
        try:
            obj = JSLiteralParser(js, m.start()).value()
        except (ValueError, IndexError, AttributeError) as e:
            print(f"Skipping object at {m.start()}: {e}")
            continue
        # keep only store records (they always carry an address + phone)
        if obj.get("address") and obj.get("phone"):
            stores.append(obj)
    return stores


def yes_no(value):
    return "Yes" if value is True else "No" if value is False else ""


def format_hours(hours):
    if not isinstance(hours, dict):
        return ""
    clean = lambda v: re.sub(r"\s*[–—-]\s*", " - ", " ".join(str(v).split()))
    days = [d for d in DAYS if d in hours] + [d for d in hours if d not in DAYS]
    return "; ".join(f"{d}: {clean(hours[d])}" for d in days)


def scrape():
    """Return every location as a DataFrame (used by the location monitor)."""
    session = requests.Session()
    stores = extract_stores(fetch_bundle(session))
    if not stores:
        raise RuntimeError("No stores parsed from bundle")

    records = []
    for s in stores:
        hours = s.get("hours") or {}
        social = s.get("socialMedia") or {}
        external = s.get("externalUrl")
        records.append({
            "Store Slug": s.get("slug"),
            "Store Name": s.get("name"),
            "Neighborhood": s.get("neighborhood", ""),
            "Address": s.get("address"),
            "City": s.get("city"),
            "State": s.get("state"),
            "Zip": s.get("zip"),
            "Country": s.get("country"),
            "Phone": s.get("phone"),
            "Email": s.get("email"),
            "Latitude": s.get("lat"),
            "Longitude": s.get("lng"),
            "Store Hours": format_hours(hours.get("store")),
            "Grooming Hours": format_hours(hours.get("grooming")),
            "Grooming": yes_no(s.get("hasGrooming")),
            "Vet Hospital": yes_no(s.get("hasVet")),
            "Self Wash": yes_no(s.get("hasSelfWash")),
            "Adoptions": yes_no(s.get("hasAdoptions")),
            "Boarding": yes_no(s.get("hasBoarding")),
            "Grooming Phone": s.get("groomingPhone", ""),
            "Website": s.get("website", ""),
            "Store Page": external or f"{BASE}/{s.get('slug')}",
            "Google Place ID": s.get("googlePlaceId", ""),
            "Facebook": social.get("facebook", ""),
            "Instagram": social.get("instagram", ""),
        })

    df = pd.DataFrame(records).drop_duplicates(subset="Store Slug")
    df = df.sort_values(["State", "City"]).reset_index(drop=True)
    return df


def main():
    df = scrape()
    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Scraped {len(df)} locations -> {OUTPUT_CSV}")
    print(df[["Store Name", "City", "State", "Phone", "Latitude", "Longitude",
              "Grooming", "Vet Hospital", "Self Wash", "Adoptions", "Boarding"]].to_string())


if __name__ == "__main__":
    main()
