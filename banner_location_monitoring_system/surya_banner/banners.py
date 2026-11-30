"""
Surya's banners - companies this folder's scrapers cover.

Each entry points at a scraper module in this folder that exposes
`scrape() -> pandas.DataFrame`. Fields are described in ../companies.py.
"""

COMPANIES = [
    {
        "key": "best_friends_pet_care", "run_day": "mon", "company_name": "Best Friends Pet Care",
        "module": "best_pet_care", "website_url": "https://bestfriendspetcare.com",
        "locator_url": "https://bestfriendspetcare.com/locations/",
        "scraper_type": "API", "id_field": "Store ID", "min_locations": 50,
    },
    {
        "key": "chuck_and_dons", "run_day": "mon", "company_name": "Chuck & Don's",
        "module": "chunkanddont", "website_url": "https://www.chuckanddons.com",
        "locator_url": "https://stores.chuckanddons.com/",
        "scraper_type": "JSON (Next.js)", "id_field": "Store Code", "min_locations": 40,
    },
    {
        "key": "doggie_style_pets", "run_day": "mon", "company_name": "Doggie Style Pets",
        "module": "doggie_style", "website_url": "https://www.doggiestylepets.com",
        "locator_url": "https://www.doggiestylepets.com/pages/find-a-store",
        "scraper_type": "HTML", "id_field": None, "min_locations": 6,
    },
    {
        "key": "dogtopia", "run_day": "tue", "company_name": "Dogtopia",
        "module": "dogtopia", "website_url": "https://www.dogtopia.com",
        "locator_url": "https://www.dogtopia.com/location-finder/store-listing/",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 180,
    },
    {
        "key": "earthwise_pet", "run_day": "tue", "company_name": "EarthWise Pet",
        "module": "earthwisepet", "website_url": "https://earthwisepet.com",
        "locator_url": "https://earthwisepet.com/pet-stores-near-me",
        "scraper_type": "JSON (hydration)", "id_field": "Store ID", "min_locations": 100,
    },
    {
        "key": "feeders_pet_supply", "run_day": "wed", "company_name": "Feeders Pet Supply",
        "module": "Feeder", "website_url": "https://www.feederspetsupply.com",
        "locator_url": "https://www.feederspetsupply.com/pages/store-locator",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 35,
    },
    {
        "key": "friendly_pets", "run_day": "wed", "company_name": "Friendly Pets",
        "module": "friendlystore", "website_url": "https://friendlypets.com",
        "locator_url": "https://friendlypets.com/locations",
        "scraper_type": "HTML", "id_field": None, "min_locations": 1,
    },
    {
        "key": "hollywood_feed", "run_day": "sat", "company_name": "Hollywood Feed",
        "module": "hollywood", "website_url": "https://www.hollywoodfeed.com",
        "locator_url": "https://locations.hollywoodfeed.com/",
        "scraper_type": "Browser (Cloudflare)", "id_field": "Store ID", "min_locations": 120,
        "needs_browser": True,
    },
    {
        "key": "kahoots", "run_day": "wed", "company_name": "Kahoots Feed & Pet",
        "module": "kahoots", "website_url": "https://kahootsfeedandpet.com",
        "locator_url": "https://kahootsfeedandpet.com/pages/locations",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 15,
    },
    {
        "key": "krisers", "run_day": "thu", "company_name": "Kriser's Natural Pet",
        "module": "kriser", "website_url": "https://www.krisers.com",
        "locator_url": "https://stores.krisers.com/",
        "scraper_type": "JSON (Next.js)", "id_field": "Store Code", "min_locations": 12,
    },
    {
        "key": "mud_bay", "run_day": "fri", "company_name": "Mud Bay",
        "module": "mudbay", "website_url": "https://www.mudbay.com",
        "locator_url": "https://www.mudbay.com/storefinder",
        "scraper_type": "Browser (Cloudflare)", "id_field": "Store ID", "min_locations": 40,
        "needs_browser": True,
    },
    {
        "key": "pet_paradise", "run_day": "sat", "company_name": "Pet Paradise",
        "module": "petparadise", "website_url": "https://www.petparadise.com",
        "locator_url": "https://www.petparadise.com/locations",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 40,
    },
    {
        "key": "pet_food_express", "run_day": "sun", "company_name": "Pet Food Express",
        "module": "petfood", "website_url": "https://www.petfood.express",
        "locator_url": "https://www.petfood.express/stores/",
        "scraper_type": "Browser (JS API)", "id_field": "Store Number", "min_locations": 45,
        "needs_browser": True,
    },
    {
        "key": "pet_evolution", "run_day": "sat", "company_name": "Pet Evolution",
        "module": "petevolution", "website_url": "https://www.petevolution.com",
        "locator_url": "https://www.petevolution.com/pet-store-locations/",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 15,
    },
    {
        "key": "pet_depot", "run_day": "sun", "company_name": "Pet Depot",
        "module": "petdepot", "website_url": "https://petdepot.net",
        "locator_url": "https://petdepot.net/locations",
        "scraper_type": "JSON (JS bundle)", "id_field": "Store Slug", "min_locations": 8,
    },
    {
        "key": "pet_club", "run_day": "sun", "company_name": "Pet Club",
        "module": "petclub", "website_url": "https://www.petclubstores.com",
        "locator_url": "https://www.petclubstores.com/locations-1",
        "scraper_type": "HTML", "id_field": "Store Page", "min_locations": 6,
    },
    {
        "key": "pete_and_macs", "run_day": "sun", "company_name": "Pete & Mac's",
        "module": "Pete", "website_url": "https://petemac.com",
        "locator_url": "https://petemac.com/contact-us/",
        "scraper_type": "HTML (sitemap)", "id_field": "Store Page", "min_locations": 5,
    },
    {
        "key": "pets_barn", "run_day": "sun", "company_name": "Pet's Barn",
        "module": "petbarn", "website_url": "https://petsbarn.com",
        "locator_url": "https://petsbarn.com/store-locations/",
        "scraper_type": "Browser (JS API)", "id_field": "Store Number", "min_locations": 20,
        "needs_browser": True,
    },
    {
        "key": "petco", "run_day": "thu", "company_name": "Petco",
        "module": "petco", "website_url": "https://www.petco.com",
        "locator_url": "https://stores.petco.com/",
        "scraper_type": "JSON-LD (sitemap)", "id_field": "Store ID", "min_locations": 1100,
    },
    {
        "key": "pet_planet", "run_day": "sun", "company_name": "Pet Planet",
        "module": "petplanet", "website_url": "https://petplanet.ca",
        "locator_url": "https://petplanet.ca/pages/store-locator",
        # the site reuses some store IDs for different stores -> use the store page
        "scraper_type": "JSON (Shopify)", "id_field": "Store Page", "min_locations": 40,
        "country": "CA",
    },
    {
        "key": "pet_supplies_plus", "run_day": "fri", "company_name": "Pet Supplies Plus",
        "module": "petsupplies", "website_url": "https://www.petsuppliesplus.com",
        "locator_url": "https://www.petsuppliesplus.com/store-locator",
        "scraper_type": "Next.js (sitemap)", "id_field": "Store Number", "min_locations": 650,
    },
]
