# Banner Location Monitoring System

Watches company store locators every week and records which locations are
**NEW**, **REMOVED**, **UPDATED** or **UNCHANGED** compared with the previous
successful scrape. Results show up in the dashboard tab **Banner Location Monitoring**
(`index.html`).

```
<analyst>_banner/*.py ─scrape()─▶ normalize.py ──▶ validate ──▶ compare.py ──▶ Supabase (blms_*)
   (one folder per member)       one schema      blocked/partial   NEW/REMOVED/      └▶ docs/location_monitor.json
                                                 scrape = stop     UPDATED/UNCHANGED      (dashboard fallback)
```

## Files

| File | Role |
|------|------|
| `<analyst>_banner/*.py` | One folder per team member (`surya_banner/`, `komal_banner/`, ...). One scraper per company, each with `scrape() -> DataFrame` (used by the monitor) and `main()` (writes its own CSV). |
| `<analyst>_banner/banners.py` | That member's company list: name, scraper module, store-ID column, minimum expected locations. |
| `companies.py` | Team list (`ANALYSTS`) and the loader that collects every member's `banners.py`. |
| `normalize.py` | Maps every scraper's columns to one schema; normalizes state, ZIP, phone, status, and address (`North Main Street` = `N Main St`). |
| `compare.py` | Comparison engine. Pure Python, no DB. |
| `storage.py` | `SupabaseStore` (production) and `LocalStore` (JSON file, offline testing). |
| `monitor.py` | Orchestrator / CLI. |
| `schema.sql` | Supabase tables + RLS. Run once. |
| `test_compare.py` | Tests, including the 3-scrape Walmart example from the spec. |

## How a run works

1. **Scrape** each active company (`blms_companies.is_active`).
2. **Validate.** If any check fails, the run is marked `incomplete`, **nothing is saved and nothing is removed**, and it shows in *Manual Review*:
   - 0 locations, or fewer than `min_locations`
   - more than 30% fewer locations than the last successful scrape
   - under 80% of rows have city + state
3. **Compare** with the master list. Matching priority:
   1. company + official store ID (`Store ID` / `Store Code`; the store-page URL where a site has no ID)
   2. company + normalized address + ZIP
   3. company + name + city + state. This is a fallback, so the match is always flagged for **manual review** (usually an address change, not a new store).
4. **Save**: snapshot of every location seen, one change row per location, master list updated.
   Removed stores are set `is_active = false` and are never deleted. If a store comes back, it is logged as NEW with `reappeared = true`.
5. **Flag for review**:
   - name-only matches
   - mass removals (5 or more stores, and at least 10% of the company's stores)
   - removals in a run where store pages failed to load (Hollywood Feed)

The first successful run of a company is the **baseline**. Its locations are stored but no changes are logged.
UPDATED compares name, address, city, state, ZIP, phone, status, coordinates (>~100 m) and store ID.
Hours and amenities are kept in `raw_data` but not compared, because they change too often.

## Setup (separate Supabase project)

1. Create a Supabase project, then run `schema.sql` in its SQL Editor.
2. Project Settings → API: copy the **Project URL**, **anon** key and **service_role** key.
3. GitHub → repo Settings → Secrets and variables → Actions: add
   `BLMS_SUPABASE_URL` (Project URL) and `BLMS_SUPABASE_KEY` (service_role key).
4. In `index.html`, set `LM_SUPA_URL` and `LM_SUPA_ANON` (anon key only - never service_role).
5. Optional, to get changes on the very first live run: seed the baseline from the CSVs in the `<analyst>_banner/` folders:
   ```powershell
   $env:BLMS_SUPABASE_URL="..."; $env:BLMS_SUPABASE_KEY="..."
   python banner_location_monitoring_system/monitor.py --from-csv
   ```
6. `.github/workflows/weekly-location-monitor.yml` runs every day at 03:00 UTC (or manually from the Actions tab).

## Schedule: one day per company

Every company is scraped **once a week, on its own day** (`run_day` in banners.py: mon ... sun). The workflow runs
daily and picks up only the companies due that day, so no single run is long and heavy sites (Shell, Circle K,
Casey's, Petco ...) never run together. A company without `run_day` gets a fixed automatic day.

Fewer failures:
- a company that fails or comes back incomplete gets a **second attempt** at the end of the same run;
- if it still hasn't completed, it is **retried on the next 2 days** automatically;
- sites that block GitHub's servers fall back to the Zyte API (`zyte_fetch.py`, uses `ZYTE_API_KEY`).

`python monitor.py --schedule` prints the plan. When adding a big scraper, put it on a quiet day.
Manual runs (Actions tab → Run workflow): blank = today's companies; `company` = one company now;
`analyst` = one member's companies; `run_all` = everything now; `from_csv` = load starting snapshots from the CSVs.

Manual Review is view-only by default (resolve items in Table Editor → `blms_location_changes`).
To enable Confirm/Reject buttons, run the OPTIONAL block at the end of `schema.sql` and set
`LM_REVIEW_WRITABLE = true` in `index.html`.

## Commands

```powershell
python monitor.py                      # all active companies -> Supabase
python monitor.py --company dogtopia   # one company (repeatable)
python monitor.py --analyst komal      # one team member's companies (repeatable)
python monitor.py --due                # only companies due today (what the daily GitHub run does)
python monitor.py --schedule           # print which company runs on which day
python monitor.py --dry-run            # scrape + compare, print changes, write nothing
python monitor.py --local              # use data/local_state.json instead of Supabase
python monitor.py --from-csv           # use the existing *_locations.csv instead of scraping
python monitor.py --skip-browser       # skip sites that need a browser (needs_browser=True in banners.py)
python monitor.py --force              # accept a scrape that failed validation
python monitor.py --export-only        # just rewrite docs/location_monitor.json
python test_compare.py                 # run the tests
```

## Adding a company

Work only in your own folder (`<your name>_banner/`):

1. Put the scraper there with a `scrape()` function that returns a DataFrame.
   Use the usual column names: `Store ID`, `Store Name`, `Address`, `City`, `State`, `Zip`, `Phone`, `Latitude`, `Longitude`, `Status`, `Store Page`.
   Other names are mapped in `normalize.COLUMN_MAP`.
2. Add one entry to your `banners.py`, with `id_field` and `min_locations` set. The `key` must be unique across the whole team.
3. Load the starting snapshot once: `python monitor.py --from-csv --company <key>`.

The folder decides the owner: everything in `komal_banner/` shows under **Komal** on the dashboard.

To pause a company without changing code, set `is_active = false` in `blms_companies`.

## Team members

- `companies.py` → `ANALYSTS` lists every member (key = folder prefix, display name). The monitor keeps
  `blms_analysts` in sync and sets `blms_companies.analyst_id` from the folder on every run.
- Emails live only in Supabase (`blms_analysts.email`, edit in Table Editor), never in this repo. The dashboard
  cannot read them; it calls `blms_analyst_for_email()` to find out which member the logged-in user is.
- New member: add them to `ANALYSTS`, create `<key>_banner/banners.py` (copy an empty one), and set their email in Supabase.

## Dashboard tab

A row of team-member buttons (All, Surya, Komal, ...) filters every view to that member's companies. Each
person lands on their own companies the first time (matched by login email); the choice is remembered per browser.
With **All** selected, the Dashboard shows a card per member with their new / removed / updated counts and anything
waiting for review.

The tab has these views: Dashboard (stat cards, change feed, per-company summary), Companies,
New, Removed, Updated (previous → current values per field), Change Timeline, Scrape History and Manual Review.
To stay fast, the page loads only the changes (NEW / REMOVED / UPDATED) and the stores they refer to - never
the full store list (tens of thousands of rows) or UNCHANGED rows. "Active locations" is the count from each
company's last successful scrape. The full list is in Supabase (`blms_store_locations`) and the `*_locations.csv` files.
**Change Timeline** is the history view: a weekly chart of new / updated / removed locations (click a week to
filter) and a week-by-week list grouped by company. The clock button next to any store's Store page / Map links
opens that store's own history: first seen, every change, removal, and whether it is still listed.
In Manual Review, analysts can **Confirm** or **Reject** a flagged item. Only the review columns are writable by logged-in users.
The page reads the `blms_*` tables through the logged-in Supabase session. If they aren't there yet, it reads
`docs/location_monitor.json` instead.
