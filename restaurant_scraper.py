
import html
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup

SITE = "https://whatnow.com"
API = SITE + "/wp-json/wp/v2"

# Both categories feed into the same restaurant output files - no separate
# directories/files for retail, just more rows in the same dataset.
# max_posts = newest posts to take per run (the old scraper took 7 / 2 pages of 10).
CATEGORIES = [
    {"name": "restaurants", "slug": "restaurants", "max_posts": 70},
    {"name": "retail",      "slug": "retail",      "max_posts": 20},
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}
RETRIES = 3
PAUSE = 0.3   # polite delay between article requests

session = requests.Session()
session.headers.update(HEADERS)


# ── HTTP helper ───────────────────────────────────────────────────────────────
def get(url, **params):
    last = None
    for attempt in range(1, RETRIES + 1):
        try:
            r = session.get(url, params=params or None, timeout=30)
            r.raise_for_status()
            return r
        except requests.RequestException as err:
            last = err
            if attempt < RETRIES:
                print(f"   retry {attempt}/{RETRIES - 1} for {url}: {err}")
                time.sleep(5 * attempt)
    raise last


def fmt_date(value):
    """'2026-12-10T07:51:08' / '...-05:00' -> 'December 10, 2026' (old format)."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%B %d, %Y")
    except (TypeError, ValueError):
        return value or None


# ── 1. Post list ──────────────────────────────────────────────────────────────
def posts_from_api(slug, max_posts):
    cats = get(f"{API}/categories", slug=slug, _fields="id").json()
    if not cats:
        raise RuntimeError(f"category '{slug}' not found")
    out, page = [], 1
    while len(out) < max_posts:
        batch = get(f"{API}/posts", categories=cats[0]["id"], per_page=min(100, max_posts),
                    page=page, orderby="date", order="desc", _fields="date,link,title").json()
        if not batch:
            break
        out += [{"date": fmt_date(p["date"]),
                 "title": html.unescape(p["title"]["rendered"]).strip(),
                 "url": p["link"]} for p in batch]
        page += 1
    return out[:max_posts]


def posts_from_page(slug, max_posts):
    """Fallback: article links on the category page (title/date filled later)."""
    soup = BeautifulSoup(get(f"{SITE}/category/{slug}/").text, "html.parser")
    urls = []
    for a in soup.select("article h2 a[href], article h3 a[href]"):
        u = urljoin(SITE, a["href"])
        if u not in urls:
            urls.append(u)
    return [{"date": None, "title": "", "url": u} for u in urls[:max_posts]]


def list_posts(cat):
    try:
        rows = posts_from_api(cat["slug"], cat["max_posts"])
        source = "API"
    except Exception as err:  # noqa: BLE001
        print(f"⚠️  [{cat['name']}] API failed ({err}) - using the category page")
        rows = posts_from_page(cat["slug"], cat["max_posts"])
        source = "category page"
    print(f"📋 [{cat['name']}] Posts found: {len(rows)} (via {source})")
    return rows


# ── 2. Article details ────────────────────────────────────────────────────────
def clean_address(text):
    text = " ".join((text or "").split())
    return re.sub(r",\s*(USA|United States)$", "", text)   # match the older rows' format


def article_details(soup):
    address = ""
    box = soup.select_one('section[aria-label="Location"]')
    if box:
        p = box.select_one("p")
        if p:
            address = p.get_text(" ", strip=True)
        if not address:
            a = box.select_one('a[href*="google.com/maps"]')
            if a:
                address = unquote(parse_qs(urlparse(a["href"]).query).get("query", [""])[0])
    meta = lambda prop: (soup.find("meta", property=prop) or {}).get("content")  # noqa: E731
    return {"address": clean_address(address),
            "title": meta("og:title") or "",
            "date": fmt_date(meta("article:published_time")) if meta("article:published_time") else None}


# ── Scrape ────────────────────────────────────────────────────────────────────
rows, seen_urls = [], set()
for cat in CATEGORIES:
    for row in list_posts(cat):
        if row["url"] not in seen_urls:
            seen_urls.add(row["url"])
            rows.append(row)

print(f"\n📋 Total posts across categories: {len(rows)}")
if not rows:
    print("No posts found - exiting without writing files.")
    raise SystemExit(0)

for i, row in enumerate(rows, 1):
    try:
        info = article_details(BeautifulSoup(get(row["url"]).text, "html.parser"))
        row["address"] = info["address"]
        row["title"] = row["title"] or info["title"]
        row["date"] = row["date"] or info["date"]
        print(f"  [{i}/{len(rows)}] ✓ {row['title'][:60]}  |  {row['address'] or '-'}")
    except Exception as e:  # noqa: BLE001
        row.setdefault("address", "")
        print(f"  [{i}/{len(rows)}] ✗ Failed to fetch {row['url']} — {e}")
    time.sleep(PAUSE)

# ── Output directories ────────────────────────────────────────────────────────
REST_DIR = Path("data/restaurant")
REST_DIR.mkdir(parents=True, exist_ok=True)

MASTER_DIR = Path("master_file")
MASTER_DIR.mkdir(parents=True, exist_ok=True)

# ── Save CSV ──────────────────────────────────────────────────────────────────
today = datetime.now().strftime("%Y-%m-%d")
csv_file = REST_DIR / f"Daily_restaurants_{today}.csv"
df = pd.DataFrame(rows, columns=["date", "title", "address", "url"])
df.to_csv(csv_file, index=False, encoding="utf-8")
print(f"\n✅ CSV  saved → {csv_file} ({len(df)} rows)")

# ── Save JSON ─────────────────────────────────────────────────────────────────
json_payload = {
    "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    "total": len(rows),
    "data": df.to_dict(orient="records"),
}
with open("restaurant_latest.json", "w", encoding="utf-8") as f:
    json.dump(json_payload, f, ensure_ascii=False, indent=2)
print(f"✅ JSON saved → restaurant_latest.json ({len(rows)} records)")

# ── Master file — accumulates all daily results ───────────────────────────────
MASTER_FILE = MASTER_DIR / "restaurant_master.csv"

df_new = df.copy()
df_new["Date_Appended"] = today
df_new["date"] = pd.to_datetime(df_new["date"], errors="coerce")

if MASTER_FILE.exists():
    df_master = pd.read_csv(MASTER_FILE, encoding="utf-8")
    df_master["date"] = pd.to_datetime(df_master["date"], errors="coerce")
    df_master = pd.concat([df_master, df_new], ignore_index=True)
else:
    df_master = df_new

df_master = df_master.drop_duplicates(subset=["url"])
df_master = df_master.sort_values("date", ascending=False)
df_master.to_csv(MASTER_FILE, index=False, encoding="utf-8")
print(f"✅ Master file updated: {MASTER_FILE}  ({len(df_master)} total rows)")
