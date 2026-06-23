"""
run.py — CLI entry point for the LinkedIn Data Engineer job crawler.

Usage:
    python run.py                                        # use config.py defaults
    python run.py --keyword "Data Engineer" --location "Singapore"
    python run.py --dry-run                              # crawl but don't write CSV
    python run.py --output custom-output.csv
"""

import argparse
import logging
import os
import sys

from dotenv import load_dotenv

import config
from src.crawler.linkedin_crawler import crawl
from src.crawler.yoe_extractor import extract_yoe
from src.crawler.csv_writer import write_jobs

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Crawl LinkedIn Data Engineer job postings to CSV."
    )
    parser.add_argument(
        "--keyword",
        nargs="+",
        metavar="KEYWORD",
        help="Search keyword(s). Overrides config.SEARCH_KEYWORDS.",
    )
    parser.add_argument(
        "--location",
        nargs="+",
        metavar="LOCATION",
        help="Location(s) to search. Overrides config.SEARCH_LOCATIONS.",
    )
    parser.add_argument(
        "--output",
        default=config.OUTPUT_FILE,
        metavar="FILE",
        help=f"Output CSV path (default: {config.OUTPUT_FILE})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Crawl and print results but do not write CSV.",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv()

    li_at = os.getenv("LI_AT", "").strip()
    jsessionid = os.getenv("JSESSIONID", "").strip()

    if not li_at or not jsessionid:
        logger.error(
            "LI_AT and JSESSIONID must be set in .env\n"
            "Extract them from browser DevTools → Network tab → any linkedin.com request → Cookies"
        )
        sys.exit(1)

    args = parse_args()
    keywords = args.keyword or config.SEARCH_KEYWORDS
    locations = args.location or config.SEARCH_LOCATIONS
    output_file = args.output

    logger.info("Starting crawl — keywords=%s locations=%s", keywords, locations)

    # Crawl raw job data
    jobs = crawl(keywords, locations, li_at, jsessionid)

    if not jobs:
        logger.warning("No jobs collected — check cookies or search parameters")
        sys.exit(0)

    # Enrich each job with YOE extraction
    for job in jobs:
        combined_text = f"{job.get('description', '')}\n{job.get('requirements', '')}"
        yoe = extract_yoe(combined_text)
        job["yoe_min"] = yoe["yoe_min"]
        job["yoe_raw"] = yoe["yoe_raw"]

    logger.info("Fetched %d jobs total", len(jobs))

    if args.dry_run:
        logger.info("--dry-run: skipping CSV write")
        for job in jobs[:5]:
            print(f"  [{job['job_id']}] {job['company_name']} — {job['role']} ({job['location']})")
        if len(jobs) > 5:
            print(f"  ... and {len(jobs) - 5} more")
        sys.exit(0)

    # Write to CSV with deduplication
    written = write_jobs(jobs, output_file)
    skipped = len(jobs) - written

    print(f"\nDone — fetched: {len(jobs)}  written: {written}  skipped (duplicates): {skipped}")
    print(f"Output: {output_file}")


if __name__ == "__main__":
    main()
