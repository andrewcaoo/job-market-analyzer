"""
linkedin_crawler.py — LinkedIn job search pagination + detail page fetcher.

Search pagination: requests (fast, no JS needed for listing cards).
Detail fetch: Playwright headless Chromium (required — detail pages are JS-rendered).
Auth cookies (li_at + JSESSIONID) injected into both.
"""

import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, BrowserContext, Page

import config

# Thread-local storage: each worker thread keeps its own Playwright browser alive
# across multiple jobs, avoiding the 2–3s browser-launch overhead per job.
_tl = threading.local()

logger = logging.getLogger(__name__)

# LinkedIn endpoints
_SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
_DETAIL_URL = "https://www.linkedin.com/jobs/view/{job_id}/"
# Public detail URL — bypasses auth redirect for Playwright (no login required)
_DETAIL_PUBLIC_URL = "https://www.linkedin.com/jobs/view/{job_id}/?trk=public_jobs_topcard-title"

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_RETRYABLE_NAVIGATION_ERRORS = (
    "ERR_ABORTED",
    "ERR_CONNECTION_RESET",
    "ERR_CONNECTION_CLOSED",
    "ERR_HTTP2_PROTOCOL_ERROR",
    "Connection closed while reading from the driver",
    "Target page, context or browser has been closed",
)


def build_session(li_at: str, jsessionid: str) -> requests.Session:
    """
    Create a requests.Session for the guest search API.
    No auth cookies — the guest search endpoint redirects when cookies are present.
    """
    session = requests.Session()
    session.headers.update(_DEFAULT_HEADERS)
    return session


def _build_browser_context(playwright, li_at: str, jsessionid: str) -> BrowserContext:
    """
    Launch headless Chromium for detail page fetching.
    No auth cookies — LinkedIn's bot detection rejects headless sessions with cookies,
    causing redirect loops. The public ?trk= URL works without authentication.
    """
    browser = playwright.chromium.launch(headless=True)
    context = browser.new_context(
        user_agent=_DEFAULT_HEADERS["User-Agent"],
        locale="en-US",
    )
    return context


def _extract_job_id(card: BeautifulSoup) -> Optional[str]:
    """Extract numeric job ID from data-entity-urn or anchor href."""
    urn = card.get("data-entity-urn", "")
    match = re.search(r":(\d+)$", urn)
    if match:
        return match.group(1)
    anchor = card.select_one("a[href*='/jobs/view/']")
    if anchor:
        href_match = re.search(r"/jobs/view/(\d+)", anchor.get("href", ""))
        if href_match:
            return href_match.group(1)
    return None


def fetch_search_page(
    session: requests.Session, keyword: str, location: str, start: int
) -> list[dict]:
    """
    Fetch one page of job search results via requests (no JS needed).
    Returns list of partial job dicts: job_id, company_name, role, location, job_url, posted_date.
    """
    params = {
        "keywords": keyword,
        "start": start,
        "count": config.SEARCH_COUNT,
        "f_JT": "F",   # Full-time only
        "f_WT": "2",   # Work type: 2=remote
    }
    # Use geoId for location — empty string means worldwide (geoId=92000000).
    # Passing location as a text string without geoId defaults to US results.
    if location:
        params["location"] = location
        params["geoId"] = config.GEO_IDS.get(location, "")
    else:
        params["geoId"] = "92000000"  # LinkedIn worldwide geoId
    try:
        resp = session.get(_SEARCH_URL, params=params, timeout=(5, 15))
        if resp.status_code == 429:
            logger.warning("Rate limited (429) on search — sleeping 60s")
            time.sleep(60)
            resp = session.get(_SEARCH_URL, params=params, timeout=(5, 15))
        if resp.status_code in (401, 403):
            raise RuntimeError(
                f"Auth error {resp.status_code} — session cookies expired. Update .env"
            )
        resp.raise_for_status()
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("Search page failed (start=%d): %s", start, exc)
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    cards = soup.select("div.base-card") or soup.select("li.result-card")
    if not cards:
        return []

    jobs = []
    for card in cards:
        job_id = _extract_job_id(card)
        if not job_id:
            continue
        company_el = card.select_one(
            "h4.base-search-card__subtitle a, "
            ".base-search-card__subtitle a, "
            "h4.base-search-card__subtitle"
        )
        role_el = card.select_one("h3.base-search-card__title")
        loc_el = card.select_one(".job-search-card__location")
        time_el = card.select_one("time[datetime]")
        jobs.append({
            "job_id": job_id,
            "company_name": company_el.get_text(strip=True) if company_el else "",
            "role": role_el.get_text(strip=True) if role_el else "",
            "location": loc_el.get_text(strip=True) if loc_el else location,
            "job_url": _DETAIL_URL.format(job_id=job_id),
            "posted_date": time_el.get("datetime", "") if time_el else "",
        })
    return jobs


# Section headers that typically introduce requirements/qualifications in job descriptions
_REQ_HEADERS = re.compile(
    r'^(requirements?|qualifications?|what you.ll need|what we.re looking for|'
    r'preferred qualifications?|minimum qualifications?|basic qualifications?|'
    r'who are you\??|about you|skills? (required|needed)|experience required)',
    re.IGNORECASE | re.MULTILINE,
)


def _extract_requirements_section(description: str) -> str:
    """
    Extract the requirements/qualifications section from a full job description.
    Splits on common section headers. Returns full description if no header found.
    """
    match = _REQ_HEADERS.search(description)
    if match:
        return description[match.start():].strip()
    return description


def _navigate_with_retry(page: Page, url: str, job_id: str) -> bool:
    """
    Navigate to url and wait for the job description selector.
    On 429 (chrome-error or HTTP ERROR 429 in page body), sleeps DELAY_RATE_LIMIT
    seconds and retries once. Returns True on success, False on failure.
    """
    for attempt in range(2):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
        except Exception as exc:
            err_str = str(exc)
            # Redirect loop = auth failure, not transient — fail immediately, no retry
            if "ERR_TOO_MANY_REDIRECTS" in err_str:
                logger.warning("Redirect loop (auth failure) for job_id=%s", job_id)
                return False
            if "chrome-error" in err_str:
                if attempt == 0:
                    logger.warning(
                        "chrome-error for job_id=%s — sleeping %ds then retrying",
                        job_id, config.DELAY_RATE_LIMIT,
                    )
                    time.sleep(config.DELAY_RATE_LIMIT)
                    continue
            logger.warning("Playwright navigation failed job_id=%s: %s", job_id, exc)
            return False

        # Detect redirect to LinkedIn homepage — bot detection kicked in
        current_url = page.url
        if "/jobs/view/" not in current_url:
            logger.warning(
                "Redirected away from job page (landed on %s) for job_id=%s — skipping",
                current_url, job_id,
            )
            return False

        # Check for 429 error rendered in page body
        try:
            content = page.content()
            if "HTTP ERROR 429" in content or "429 Too Many Requests" in content:
                if attempt == 0:
                    logger.warning(
                        "429 in page body for job_id=%s — sleeping %ds then retrying",
                        job_id, config.DELAY_RATE_LIMIT,
                    )
                    time.sleep(config.DELAY_RATE_LIMIT)
                    continue
                logger.warning("Still 429 after retry for job_id=%s — skipping", job_id)
                return False
        except Exception:
            pass

        try:
            page.wait_for_selector(
                "div.show-more-less-html__markup, "
                "div.jobs-description__content, "
                "div.description__text, "
                "div[class*='description'], "
                "section.show-more-less-html, "
                "div#job-details",
                timeout=10000,
            )
            return True
        except Exception:
            # Selector not found — page may have loaded with a different layout.
            # Return True anyway so fetch_job_detail_playwright can attempt a broader parse.
            logger.debug("Known selectors not found for job_id=%s — will attempt broad parse", job_id)
            return True

    return False


def fetch_job_detail_playwright(page: Page, job_id: str) -> dict:
    """
    Fetch full job detail using a Playwright page (handles JS rendering).
    Uses the public ?trk= URL — LinkedIn serves description/requirements without login.
    Applicant count and salary are gated behind login and won't be available here;
    those fields require a proper browser session that Playwright cannot replicate
    without triggering LinkedIn's bot detection.
    Returns dict with: description, requirements, salary_range, applicant_count.
    """
    url = _DETAIL_PUBLIC_URL.format(job_id=job_id)
    success = _navigate_with_retry(page, url, job_id)
    if not success:
        return {}

    html = page.content()
    soup = BeautifulSoup(html, "lxml")

    # Description block — try known selectors first, then progressively broader fallbacks
    desc_el = soup.select_one(
        "div.show-more-less-html__markup, "
        "div.jobs-description__content, "
        "div.description__text, "
        "div#job-details, "
        "section.show-more-less-html, "
        "div[class*='description__text'], "
        "div[class*='jobs-description']"
    )
    # Last-resort fallback: grab the main content area
    if not desc_el:
        desc_el = soup.select_one("main, article, div[class*='content']")
    description = desc_el.get_text(separator="\n", strip=True) if desc_el else ""

    # Requirements: extract section starting at a requirements/qualifications header.
    # LinkedIn rarely has a separate HTML block — parse from description text instead.
    requirements = _extract_requirements_section(description)

    # Salary (often absent)
    salary_el = soup.select_one(
        "div.salary, span.compensation__salary, "
        ".job-details-jobs-unified-top-card__job-insight span"
    )
    salary_range = salary_el.get_text(strip=True) if salary_el else ""

    # Applicant count — authenticated page uses different class names than public page
    applicant_el = soup.select_one(
        "span.num-applicants__caption, "
        "figcaption.num-applicants__caption, "
        ".jobs-unified-top-card__applicant-count, "
        ".jobs-unified-top-card__subtitle-primary-grouping span, "
        "span.tvm__text--positive"
    )
    applicant_count = applicant_el.get_text(strip=True) if applicant_el else ""

    if not description:
        logger.warning("Empty description after Playwright render for job_id=%s", job_id)

    return {
        "description": description,
        "requirements": requirements,
        "salary_range": salary_range,
        "applicant_count": applicant_count,
    }


# Role title keywords that indicate a data engineering position
_RELEVANT_ROLE_PATTERN = re.compile(
    r'data\s*(engineer|engineering|pipeline|platform|warehouse|lake|analyst)|'
    r'analytics\s*engineer|'
    r'etl\s*engineer|'
    r'sql\s*engineer|'
    r'bi\s*engineer',
    re.IGNORECASE,
)


def _is_relevant_role(role: str) -> bool:
    """Return True if the role title matches a data engineering position."""
    return bool(_RELEVANT_ROLE_PATTERN.search(role))


def _get_thread_page() -> Page:
    """
    Return a reusable Playwright page for the current worker thread.
    Launches a browser + context on first call; reuses them on subsequent calls.
    Each thread owns exactly one browser process for its lifetime.
    """
    if not hasattr(_tl, "page") or _tl.page.is_closed():
        _tl.pw_mgr = sync_playwright().__enter__()
        browser = _tl.pw_mgr.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=_DEFAULT_HEADERS["User-Agent"],
            locale="en-US",
        )
        _tl.page = context.new_page()
    return _tl.page


def _fetch_detail_worker(card: dict, worker_slot: int) -> dict:
    """
    Worker function for concurrent detail fetching.
    worker_slot is the position within the worker pool (0..DETAIL_WORKERS-1),
    used only for the initial stagger to space out the first burst of requests.
    The thread-local browser is reused across jobs — no per-job launch overhead.
    """
    # Stagger only by slot (0..DETAIL_WORKERS-1), not by job index.
    # This spaces out the initial burst without penalising later jobs.
    stagger = worker_slot * random.uniform(1.5, 3.0)
    time.sleep(stagger)

    page = _get_thread_page()
    detail = fetch_job_detail_playwright(page, card["job_id"])
    if not detail:
        logger.warning("Empty detail for job_id=%s", card["job_id"])
    # Per-request delay — each worker sleeps independently, so concurrent workers
    # don't all hammer LinkedIn at the same moment after their fetches complete.
    time.sleep(random.uniform(config.DELAY_DETAIL_MIN, config.DELAY_DETAIL_MAX))
    return {**card, **detail}


def _fetch_details_concurrent(cards: list[dict]) -> list[dict]:
    """
    Fetch detail pages for a batch of cards concurrently using a thread pool.
    Each worker thread owns a persistent Playwright browser (no per-job launch).
    Pool size is capped at DETAIL_WORKERS. Results are returned in original card order.
    """
    if not cards:
        return []

    n_workers = min(config.DETAIL_WORKERS, len(cards))
    results: dict[str, dict] = {}

    with ThreadPoolExecutor(max_workers=n_workers) as executor:
        futures = {
            # worker_slot cycles 0..n_workers-1 so stagger is always small
            executor.submit(_fetch_detail_worker, card, i % n_workers): card["job_id"]
            for i, card in enumerate(cards)
        }
        for future in as_completed(futures):
            job_id = futures[future]
            try:
                results[job_id] = future.result()
            except Exception as exc:
                logger.warning("Detail worker failed for job_id=%s: %s", job_id, exc)

    # Preserve original order
    return [results[c["job_id"]] for c in cards if c["job_id"] in results]


def crawl(
    keywords: list[str],
    locations: list[str],
    li_at: str,
    jsessionid: str,
) -> list[dict]:
    """
    Main crawl loop: keyword × location × pages.
    Search pagination is sequential (requests); detail fetches within each page
    run concurrently — each worker spawns its own Playwright instance.
    Returns list of complete job dicts ready for CSV output.
    """
    session = build_session(li_at, jsessionid)
    seen_ids: set[str] = set()
    all_jobs: list[dict] = []

    for keyword in keywords:
        for location in locations:
            logger.info("Crawling: keyword=%r location=%r", keyword, location)
            empty_page_streak = 0

            for page_num in range(config.MAX_PAGES):
                start = page_num * config.SEARCH_COUNT
                cards = fetch_search_page(session, keyword, location, start)

                if not cards:
                    logger.info("No more results at start=%d — moving on", start)
                    break

                new_cards = [c for c in cards if c["job_id"] not in seen_ids]
                if not new_cards:
                    logger.info("All results on page already seen — stopping")
                    break

                # Filter out irrelevant roles — keep only data engineering titles
                relevant_cards = [c for c in new_cards if _is_relevant_role(c["role"])]
                skipped = len(new_cards) - len(relevant_cards)
                if skipped:
                    logger.info("Filtered out %d irrelevant roles on this page", skipped)

                # Track consecutive pages with no relevant results for early exit
                if not relevant_cards:
                    empty_page_streak += 1
                    if empty_page_streak >= config.MAX_EMPTY_PAGES:
                        logger.info(
                            "%d consecutive pages with no relevant jobs — stopping early",
                            empty_page_streak,
                        )
                        break
                else:
                    empty_page_streak = 0

                # Mark all relevant IDs as seen before concurrent fetch
                for card in relevant_cards:
                    seen_ids.add(card["job_id"])

                # Fetch all details for this page concurrently
                page_jobs = _fetch_details_concurrent(relevant_cards)
                all_jobs.extend(page_jobs)

                logger.info(
                    "Page %d/%d done — %d new jobs (total: %d)",
                    page_num + 1, config.MAX_PAGES, len(page_jobs), len(all_jobs),
                )
                page_delay = random.uniform(config.DELAY_PAGE_MIN, config.DELAY_PAGE_MAX)
                logger.debug("Sleeping %.1fs before next page", page_delay)
                time.sleep(page_delay)

    logger.info("Crawl complete — %d jobs collected", len(all_jobs))
    return all_jobs
