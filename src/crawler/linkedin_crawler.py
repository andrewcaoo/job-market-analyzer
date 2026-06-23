"""
linkedin_crawler.py - LinkedIn job search pagination + detail page fetcher.

Search pagination: requests (fast, no JS needed for listing cards).
Detail fetch: Playwright headless Chromium (required because detail pages are JS-rendered).
Auth cookies (li_at + JSESSIONID) are required by the CLI but detail fetches use
the public job URL to reduce auth-wall and bot-detection issues.

Applicant count strategy (in order):
  1. requests + BeautifulSoup on authenticated HTML (fast, no JS needed for most counts)
  2. Playwright with auth cookies injected (fallback for <25-applicant badge jobs only)
"""

import logging
import random
import re
import threading
import time
from typing import Optional

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import BrowserContext, Page, sync_playwright

import config

_tl = threading.local()
logger = logging.getLogger(__name__)

_SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
_DETAIL_URL = "https://www.linkedin.com/jobs/view/{job_id}/"
_DETAIL_PUBLIC_URL = "https://www.linkedin.com/jobs/view/{job_id}/?trk=public_jobs_topcard-title"
_VOYAGER_JOB_URL = "https://www.linkedin.com/voyager/api/jobs/jobPostings/{job_id}"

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

_REQ_HEADERS = re.compile(
    r"^(requirements?|qualifications?|what you.ll need|what we.re looking for|"
    r"preferred qualifications?|minimum qualifications?|basic qualifications?|"
    r"who are you\??|about you|skills? (required|needed)|experience required)",
    re.IGNORECASE | re.MULTILINE,
)

_RELEVANT_ROLE_PATTERN = re.compile(
    r"data\s*(engineer|engineering|pipeline|platform|warehouse|lake|analyst)|"
    r"analytics\s*engineer|"
    r"etl\s*engineer|"
    r"sql\s*engineer|"
    r"bi\s*engineer",
    re.IGNORECASE,
)


def build_session(li_at: str, jsessionid: str) -> requests.Session:
    """
    Create a requests.Session for the guest search API and Voyager API calls.
    Auth cookies are injected for Voyager — the guest search endpoint ignores them.
    """
    session = requests.Session()
    session.headers.update(_DEFAULT_HEADERS)
    if li_at:
        session.cookies.set("li_at", li_at, domain=".linkedin.com")
    if jsessionid:
        session.cookies.set("JSESSIONID", jsessionid, domain=".linkedin.com")
    return session


def _build_browser_context(playwright, li_at: str, jsessionid: str) -> BrowserContext:
    """
    Launch headless Chromium for detail page fetching.
    No auth cookies: LinkedIn tends to reject headless authenticated sessions.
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
    Returns partial job dicts with search-card metadata only.
    """
    params = {
        "keywords": keyword,
        "start": start,
        "count": config.SEARCH_COUNT,
        "f_JT": "F",
        "f_WT": "2",
    }
    if location:
        params["location"] = location
        params["geoId"] = config.GEO_IDS.get(location, "")
    else:
        params["geoId"] = "92000000"
    try:
        resp = session.get(_SEARCH_URL, params=params, timeout=(5, 15))
        if resp.status_code == 429:
            logger.warning("Rate limited (429) on search - sleeping 60s")
            time.sleep(60)
            resp = session.get(_SEARCH_URL, params=params, timeout=(5, 15))
        if resp.status_code in (401, 403):
            raise RuntimeError(
                f"Auth error {resp.status_code} - session cookies expired. Update .env"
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


def _extract_requirements_section(description: str) -> str:
    """
    Extract the requirements section from a full job description.
    Returns the full description if no matching header is found.
    """
    match = _REQ_HEADERS.search(description)
    if match:
        return description[match.start():].strip()
    return description


_BADGE_SENTINEL = "badge"  # Returned when server HTML shows the <25 badge — triggers Playwright fallback.


def fetch_applicant_count(session: requests.Session, job_id: str):
    """
    Fetch real applicant count from the authenticated LinkedIn job page via requests.

    Returns:
      int   — real numeric count
      "badge" — server HTML shows "Be among the first 25 applicants" badge;
                caller should fall back to Playwright+auth for the real JS-rendered count
      None  — any other failure (auth error, network, no match)
    """
    if not session.cookies.get("li_at"):
        logger.debug("li_at missing — skipping applicant count fetch for job_id=%s", job_id)
        return None

    url = _DETAIL_URL.format(job_id=job_id)
    try:
        resp = session.get(url, timeout=(5, 10))
        if resp.status_code in (401, 403):
            logger.warning("Auth error %d fetching applicant count for job_id=%s - cookies may be expired", resp.status_code, job_id)
            return None
        if resp.status_code == 429:
            logger.warning("Rate limited (429) fetching applicant count for job_id=%s", job_id)
            return None
        if not resp.ok:
            logger.warning("HTTP %d fetching applicant count for job_id=%s", resp.status_code, job_id)
            return None

        # Strategy 1: CSS-selectable figcaption (works for "Over 200 applicants" on public/auth pages).
        soup = BeautifulSoup(resp.text, "lxml")
        caption_el = soup.select_one("figcaption.num-applicants__caption")
        if caption_el:
            caption_text = caption_el.get_text(strip=True)
            # Badge text check FIRST — "Be among the first 25 applicants" contains a number
            # but it's not a real count; real count only available via JS rendering with auth.
            if re.search(r"be among the first", caption_text, re.IGNORECASE):
                logger.debug("Badge text detected for job_id=%s — will try Playwright fallback", job_id)
                return _BADGE_SENTINEL
            # Matches "Over 200 applicants", "200 applicants", "200+ applicants"
            m = re.search(r"(\d[\d,]*)\+?\s+applicants?", caption_text, re.IGNORECASE)
            if m:
                return int(m.group(1).replace(",", ""))

        # Strategy 2: double-escaped React JSON blob inside a <script> tag.
        # Handles both "N applicants" and "Over N applicants" forms.
        match = (
            re.search(r'\\"children\\":\[\\"(?:Over )?(\d[\d,]*\+?)\s+applicants?\\"\]', resp.text)
            or re.search(r'"children":\["(?:Over )?(\d[\d,]*\+?)\s+applicants?"\]', resp.text)
        )
        if match:
            raw = match.group(1).replace(",", "").rstrip("+")
            return int(raw)
        return None
    except Exception as exc:
        logger.debug("Applicant count fetch failed for job_id=%s: %s", job_id, exc)
        return None


def _fetch_applicant_count_playwright(job_id: str, li_at: str, jsessionid: str) -> Optional[int]:
    """
    Playwright fallback for applicant count when requests-based fetch returns the badge sentinel.
    Reuses the thread-local browser (already running) to open a temporary authenticated context.
    The temporary context is always closed after use to avoid cookie leakage into the main context.
    """
    try:
        # Reuse the thread-local browser — avoids nesting a second sync_playwright() event loop.
        browser = getattr(_tl, "browser", None)
        if browser is None or not browser.is_connected():
            logger.debug("No live browser for Playwright auth fallback job_id=%s — skipping", job_id)
            return None

        auth_context = browser.new_context(
            user_agent=_DEFAULT_HEADERS["User-Agent"],
            locale="en-US",
        )
        auth_context.add_cookies([
            {"name": "li_at", "value": li_at, "domain": ".linkedin.com", "path": "/"},
            {"name": "JSESSIONID", "value": jsessionid, "domain": ".linkedin.com", "path": "/"},
        ])
        auth_page = auth_context.new_page()
        try:
            url = _DETAIL_URL.format(job_id=job_id)
            auth_page.goto(url, wait_until="domcontentloaded", timeout=20000)
            try:
                auth_page.wait_for_selector(
                    "figcaption.num-applicants__caption, "
                    ".jobs-unified-top-card__applicant-count, "
                    "span.tvm__text--positive",
                    timeout=8000,
                )
            except Exception:
                pass  # Best-effort — parse whatever loaded

            soup = BeautifulSoup(auth_page.content(), "lxml")
            for selector in (
                "figcaption.num-applicants__caption",
                ".jobs-unified-top-card__applicant-count",
                "span.tvm__text--positive",
            ):
                el = soup.select_one(selector)
                if el:
                    text = el.get_text(strip=True)
                    # Skip badge text — if auth didn't help, return None
                    if re.search(r"be among the first", text, re.IGNORECASE):
                        return None
                    return text
                    # m = re.search(r"(\d[\d,]*)\+?\s+applicants?", text, re.IGNORECASE)
                    # if m:
                    #     return int(m.group(1).replace(",", ""))
            return None
        finally:
            auth_page.close()
            auth_context.close()
    except Exception as exc:
        logger.debug("Playwright auth fallback failed for job_id=%s: %s", job_id, exc)
        return None


def _navigate_with_retry(page: Page, url: str, job_id: str) -> bool:
    """
    Navigate to a job detail URL and wait for the description selector.
    Retries once on rate limit or transient browser transport failures.
    """
    for attempt in range(2):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
        except Exception as exc:
            err_str = str(exc)
            if "ERR_TOO_MANY_REDIRECTS" in err_str:
                logger.warning("Redirect loop (auth failure) for job_id=%s", job_id)
                return False
            if "chrome-error" in err_str and attempt == 0:
                logger.warning(
                    "chrome-error for job_id=%s - sleeping %ds then retrying",
                    job_id, config.DELAY_RATE_LIMIT,
                )
                time.sleep(config.DELAY_RATE_LIMIT)
                continue
            if any(marker in err_str for marker in _RETRYABLE_NAVIGATION_ERRORS) and attempt == 0:
                logger.warning(
                    "Transient Playwright navigation failure for job_id=%s - retrying once: %s",
                    job_id, exc,
                )
                time.sleep(2)
                continue
            logger.warning("Playwright navigation failed job_id=%s: %s", job_id, exc)
            return False

        current_url = page.url
        if "/jobs/view/" not in current_url:
            logger.warning(
                "Redirected away from job page (landed on %s) for job_id=%s - skipping",
                current_url, job_id,
            )
            return False

        try:
            content = page.content()
            if "HTTP ERROR 429" in content or "429 Too Many Requests" in content:
                if attempt == 0:
                    logger.warning(
                        "429 in page body for job_id=%s - sleeping %ds then retrying",
                        job_id, config.DELAY_RATE_LIMIT,
                    )
                    time.sleep(config.DELAY_RATE_LIMIT)
                    continue
                logger.warning("Still 429 after retry for job_id=%s - skipping", job_id)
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
            logger.debug(
                "Known selectors not found for job_id=%s - will attempt broad parse",
                job_id,
            )
            return True

    return False


def fetch_job_detail_playwright(page: Page, job_id: str) -> dict:
    """
    Fetch full job detail using a Playwright page.
    Returns description, requirements, salary_range, and applicant_count.
    """
    url = _DETAIL_PUBLIC_URL.format(job_id=job_id)
    success = _navigate_with_retry(page, url, job_id)
    if not success:
        return {}

    html = page.content()
    soup = BeautifulSoup(html, "lxml")

    desc_el = soup.select_one(
        "div.show-more-less-html__markup, "
        "div.jobs-description__content, "
        "div.description__text, "
        "div#job-details, "
        "section.show-more-less-html, "
        "div[class*='description__text'], "
        "div[class*='jobs-description']"
    )
    if not desc_el:
        desc_el = soup.select_one("main, article, div[class*='content']")
    description = desc_el.get_text(separator="\n", strip=True) if desc_el else ""

    requirements = _extract_requirements_section(description)

    salary_el = soup.select_one(
        "div.salary, span.compensation__salary, "
        ".job-details-jobs-unified-top-card__job-insight span"
    )
    salary_range = salary_el.get_text(strip=True) if salary_el else ""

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


def _is_relevant_role(role: str) -> bool:
    """Return True if the role title matches a data engineering position."""
    return bool(_RELEVANT_ROLE_PATTERN.search(role))


def _get_thread_page() -> Page:
    """
    Return a reusable Playwright page for the current worker thread.
    Rebuilds the thread-local browser stack when no live page exists.
    """
    if not hasattr(_tl, "page") or _tl.page.is_closed():
        _tl.pw_mgr = sync_playwright().__enter__()
        _tl.browser = _tl.pw_mgr.chromium.launch(headless=True)
        _tl.context = _tl.browser.new_context(
            user_agent=_DEFAULT_HEADERS["User-Agent"],
            locale="en-US",
        )
        _tl.page = _tl.context.new_page()
    return _tl.page


def _reset_thread_page() -> None:
    """Close and discard any broken Playwright objects for the current worker thread."""
    for attr in ("page", "context", "browser"):
        obj = getattr(_tl, attr, None)
        if obj:
            try:
                obj.close()
            except Exception:
                pass
            try:
                delattr(_tl, attr)
            except AttributeError:
                pass

    pw_mgr = getattr(_tl, "pw_mgr", None)
    if pw_mgr:
        try:
            pw_mgr.__exit__(None, None, None)
        except Exception:
            pass
        try:
            delattr(_tl, "pw_mgr")
        except AttributeError:
            pass


def _fetch_detail_worker(card: dict, worker_slot: int, session: requests.Session, li_at: str, jsessionid: str) -> Optional[dict]:
    """
    Fetch one job detail with a reusable Playwright session.
    If the session is dead, rebuild it once and retry.
    Overlays real applicant count after Playwright fetch:
      - requests+BeautifulSoup (fast path)
      - Playwright+auth fallback if requests returns the <25 badge sentinel
    """
    try:
        for attempt in range(2):
            if attempt > 0:
                logger.info(
                    "Rebuilding Playwright session and retrying detail fetch for job_id=%s",
                    card["job_id"],
                )
                _reset_thread_page()
                time.sleep(2)

            page = _get_thread_page()
            detail = fetch_job_detail_playwright(page, card["job_id"])
            if detail.get("description"):
                count_result = fetch_applicant_count(session, card["job_id"])
                if count_result == _BADGE_SENTINEL:
                    # Badge text detected — real count only available via JS rendering with auth.
                    logger.debug("Trying Playwright+auth fallback for job_id=%s", card["job_id"])
                    count_result = _fetch_applicant_count_playwright(card["job_id"], li_at, jsessionid)
                if count_result is not None:
                    detail["applicant_count"] = str(count_result)
                return {**card, **detail}

        logger.warning("Empty detail for job_id=%s", card["job_id"])
        return None
    finally:
        time.sleep(random.uniform(config.DELAY_DETAIL_MIN, config.DELAY_DETAIL_MAX))


def _fetch_details_concurrent(cards: list[dict], session: requests.Session, li_at: str, jsessionid: str) -> list[dict]:
    """
    Fetch detail pages for a batch of cards using one stable Playwright session.
    The function name is kept for compatibility with the rest of the crawler.
    """
    if not cards:
        return []

    results: list[dict] = []
    for card in cards:
        try:
            result = _fetch_detail_worker(card, worker_slot=0, session=session, li_at=li_at, jsessionid=jsessionid)
            if result:
                results.append(result)
        except Exception as exc:
            logger.warning("Detail worker failed for job_id=%s: %s", card["job_id"], exc)
            _reset_thread_page()

    return results


def crawl(
    keywords: list[str],
    locations: list[str],
    li_at: str,
    jsessionid: str,
) -> list[dict]:
    """
    Main crawl loop: keyword x location x pages.
    Search pagination is sequential; detail fetches within each page run concurrently.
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
                    logger.info("No more results at start=%d - moving on", start)
                    break

                new_cards = [c for c in cards if c["job_id"] not in seen_ids]
                if not new_cards:
                    logger.info("All results on page already seen - stopping")
                    break

                relevant_cards = [c for c in new_cards if _is_relevant_role(c["role"])]
                skipped = len(new_cards) - len(relevant_cards)
                if skipped:
                    logger.info("Filtered out %d irrelevant roles on this page", skipped)

                if not relevant_cards:
                    empty_page_streak += 1
                    if empty_page_streak >= config.MAX_EMPTY_PAGES:
                        logger.info(
                            "%d consecutive pages with no relevant jobs - stopping early",
                            empty_page_streak,
                        )
                        break
                else:
                    empty_page_streak = 0

                page_jobs = _fetch_details_concurrent(relevant_cards, session, li_at, jsessionid)
                for job in page_jobs:
                    seen_ids.add(job["job_id"])
                all_jobs.extend(page_jobs)

                logger.info(
                    "Page %d/%d done - %d new jobs (total: %d)",
                    page_num + 1, config.MAX_PAGES, len(page_jobs), len(all_jobs),
                )
                page_delay = random.uniform(config.DELAY_PAGE_MIN, config.DELAY_PAGE_MAX)
                logger.debug("Sleeping %.1fs before next page", page_delay)
                time.sleep(page_delay)

    logger.info("Crawl complete - %d jobs collected", len(all_jobs))
    return all_jobs
