"""
Shuvechha's banners - companies this folder's scrapers cover.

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
]
