"""
Moksh's banners - companies this folder's scrapers cover.

How to add a company:
  1. Put the scraper in this folder (e.g. walmart.py). It needs
       OUTPUT_CSV = "walmart_locations.csv"
       def scrape():   -> returns a pandas DataFrame of every location
       def main():     -> df = scrape(); df.to_csv(OUTPUT_CSV, ...)
     Use the usual columns: Store ID, Store Name, Address, City, State, Zip,
     Phone, Latitude, Longitude, Status, Store Page.
  2. Add an entry below (see surya_banner/banners.py for examples), e.g.
     {
         "key": "walmart", "company_name": "Walmart",
         "module": "walmart", "website_url": "https://www.walmart.com",
         "locator_url": "https://www.walmart.com/store-directory",
         "scraper_type": "HTML", "id_field": "Store ID", "min_locations": 4000,
     },
  3. Load the starting snapshot from the CSV once:
       python banner_location_monitoring_system/monitor.py --from-csv --company walmart
"""

COMPANIES = [
    {
        "key": "shell", "run_day": "mon", "company_name": "Shell",
        "module": "shell", "website_url": "https://www.shell.us",
        "locator_url": "https://www.shell.us/shell-stations/station-locator.html",
        "scraper_type": "API (map boxes)", "id_field": "Store Number", "min_locations": 11000,
    },
    {
        "key": "circle_k", "run_day": "tue", "company_name": "Circle K",
        "module": "circlek", "website_url": "https://www.circlek.com",
        "locator_url": "https://www.circlek.com/stations",
        "scraper_type": "HTML", "id_field": "Store ID", "min_locations": 5700,
    },
    {
        "key": "caseys", "run_day": "wed", "company_name": "Casey's",
        "module": "caseys", "website_url": "https://www.caseys.com",
        "locator_url": "https://www.caseys.com/locations/map",
        "scraper_type": "GraphQL (browser / Zyte)", "id_field": "Store Number", "min_locations": 2500,
        "needs_browser": True,
    },
    {
        "key": "quiktrip", "run_day": "thu", "company_name": "QuikTrip",
        "module": "quicktrip", "website_url": "https://www.quiktrip.com",
        "locator_url": "https://locations.quiktrip.com/",
        "scraper_type": "HTML (JSON-LD)", "id_field": "Store Number", "min_locations": 1070,
    },
    {
        "key": "pilot_flying_j", "run_day": "fri", "company_name": "Pilot Flying J",
        "module": "pilot", "website_url": "https://pilotcompany.com",
        "locator_url": "https://pilotcompany.com/locations/search",
        "scraper_type": "API", "id_field": "Store Number", "min_locations": 750,
    },
    {
        "key": "loves", "run_day": "sat", "company_name": "Love's Travel Stops",
        "module": "lovetravel", "website_url": "https://www.loves.com",
        "locator_url": "https://www.loves.com/location-and-fuel-price-search",
        "scraper_type": "API", "id_field": "Store Number", "min_locations": 620,
    },
    {
        "key": "raceway", "run_day": "sat", "company_name": "RaceWay / RaceTrac",
        "module": "raceway", "website_url": "https://www.racewaystores.com",
        "locator_url": "https://www.racewaystores.com/locations",
        "scraper_type": "API", "id_field": "Store Number", "min_locations": 730,
    },
    {
        "key": "bucees", "run_day": "sat", "company_name": "Buc-ee's",
        "module": "bucces", "website_url": "https://buc-ees.com",
        "locator_url": "https://buc-ees.com/locations/",
        "scraper_type": "HTML", "id_field": "Store Number", "min_locations": 50,
    },
    {
        "key": "allsups", "run_day": "sun", "company_name": "Allsup's",
        "module": "allsup", "website_url": "https://www.allsups.com",
        "locator_url": "https://www.allsups.com/locations/",
        "scraper_type": "JSON (browser)", "id_field": "Store ID", "min_locations": 360,
        "needs_browser": True,
    },
    {
        "key": "quick_lees", "run_day": "sun", "company_name": "Quick Lee's",
        "module": "quickless", "website_url": "https://quicklees.com",
        "locator_url": "https://quicklees.com/locations",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 14,
    },
    # 7-Eleven (seven_eleven.py) is not listed yet: it only searches a few
    # Dallas-area towns (~90 of 13,000+ stores). Add it once it covers every store.
]
