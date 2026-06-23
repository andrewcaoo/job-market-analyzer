# LinkedIn Data Engineer Job Crawler

Crawls LinkedIn job postings for Data Engineering roles, extracts structured data, and outputs a ranked CSV for analysis.

## What it does

1. **Crawls** LinkedIn search results for configurable keywords (e.g. "Data Engineer") and locations
2. **Fetches** full job detail pages via headless Playwright (handles JS rendering)
3. **Extracts** applicant count from the authenticated job page (real number, not the "first 25" badge)
4. **Parses** years-of-experience requirements from job descriptions
5. **Writes** deduplicated results to a CSV, appending on each run
6. **Ranks** jobs by applicant count, YOE requirement, and salary

## Output columns

| Column | Description |
|--------|-------------|
| `job_id` | LinkedIn job ID |
| `company_name` | Hiring company |
| `role` | Job title |
| `description` | Full job description |
| `requirements` | Requirements section extracted from description |
| `yoe_min` | Minimum years of experience (parsed integer) |
| `yoe_raw` | Raw YOE string from description |
| `job_url` | LinkedIn job URL |
| `posted_date` | Date posted (ISO format) |
| `location` | Job location |
| `salary_range` | Salary if listed |
| `applicant_count` | Real applicant count (integer) |

## Setup

### 1. Install dependencies

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure credentials

Create a `.env` file:

```env
LI_AT=your_li_at_cookie_value
JSESSIONID=ajax:your_jsessionid_value
```

Get these from your browser while logged into LinkedIn:
- Open DevTools → Application → Cookies → `www.linkedin.com`
- Copy `li_at` and `JSESSIONID` values

### 3. Configure search (optional)

Edit `config.py` to change:
- `SEARCH_KEYWORDS` — job titles to search
- `SEARCH_LOCATIONS` — locations (empty string = worldwide)
- `MAX_PAGES` — pages per keyword/location (25 results/page)
- `OUTPUT_FILE` — output CSV path

## Usage

### Crawl

```bash
python src/main.py
```

Appends new jobs to `output/linkedin-de-jobs.csv`. Already-seen job IDs are skipped.

### Analyze / rank

```bash
python src/analize/analyze.py              # top 20 jobs
python src/analize/analyze.py --top 10    # top 10
python src/analize/analyze.py --input custom.csv
```

Default sort: most applicants first, then lowest YOE, then lowest salary.

## Architecture

```
src/
├── main.py                      # Entry point
├── crawler/
│   ├── linkedin_crawler.py      # Search pagination (requests) + detail fetch (Playwright)
│   │                            # fetch_applicant_count: authenticated HTML regex extraction
│   ├── csv_writer.py            # Dedup-aware CSV append
│   └── yoe_extractor.py         # Years-of-experience parser
└── analize/
    └── analyze.py               # Ranking and display
config.py                        # All tunable parameters
```

### Crawl strategy

- **Search pages**: `requests` against LinkedIn's guest API (no auth needed, fast)
- **Detail pages**: Playwright headless Chromium via public `?trk=` URL (handles JS rendering)
- **Applicant count**: Authenticated `requests` fetch of the job page + regex on the React JSON blob (the real number is only in the serialized JS, not in CSS-selectable DOM elements)
- **Anti-ban**: randomized delays between requests, sequential detail fetches (no concurrent Playwright)

## Notes

- Cookies expire periodically — update `.env` when you see 401/403 warnings in logs
- `applicant_count` will be empty if cookies are expired or the job has no count yet
- The crawler filters to Data Engineering roles only (configurable via `_RELEVANT_ROLE_PATTERN` in `linkedin_crawler.py`)
