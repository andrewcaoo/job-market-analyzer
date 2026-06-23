# LinkedIn crawler configuration

# Search parameters
SEARCH_KEYWORDS = [
    "Data Engineer",
    "Data Pipeline Engineer",
]

SEARCH_LOCATIONS = [
    "",  # empty string = no location filter (worldwide)
]

# Pagination
SEARCH_COUNT = 25    # results per page (LinkedIn max)
MAX_PAGES = 30     # pages per keyword/location combo (500 jobs max)

# Anti-ban delays (seconds)
# These defaults keep the crawl reasonably fast while still spacing requests.
DELAY_DETAIL_MIN = 3.0
DELAY_DETAIL_MAX = 6.0
DELAY_PAGE_MIN = 5.0
DELAY_PAGE_MAX = 8.0

# 429 backoff: sleep this many seconds when LinkedIn rate-limits a detail fetch
DELAY_RATE_LIMIT = 90

# Concurrent Playwright pages for detail fetching (per page batch).
# Higher = faster but more likely to trigger LinkedIn rate limits.
# Recommended: 3–5. Set to 1 to disable concurrency.
# Currently unused by the active crawler path.
# Detail fetches are sequential to avoid Playwright Node driver EPIPE crashes.
DETAIL_WORKERS = 2

# Stop a keyword/location combo after this many consecutive pages with 0 relevant jobs.
MAX_EMPTY_PAGES = 3

# Output
OUTPUT_FILE = "output/linkedin-de-jobs.csv"

# LinkedIn geoIds for location filtering.
# Empty string in SEARCH_LOCATIONS uses geoId=92000000 (worldwide).
# Add more locations here as needed.
GEO_IDS = {
    "Vietnam": "104195383",
    "Singapore": "102454443",
    "United States": "103644278",
    "United Kingdom": "101165590",
    "Germany": "101282230",
    "Australia": "101452733",
    "Canada": "101174742",
    "India": "102713980",
}

# CSV column order
OUTPUT_FIELDS = [
    "job_id",
    "company_name",
    "role",
    "description",
    "requirements",
    "yoe_min",
    "yoe_raw",
    "job_url",
    "posted_date",
    "location",
    "salary_range",
    "applicant_count",
]
