"""
csv_writer.py — Dedup-aware CSV append for LinkedIn job data.

Reads existing job_ids from the output CSV to avoid duplicate rows.
Appends only new jobs. Creates file with header if it doesn't exist.
Encoding: utf-8-sig (BOM) for Excel compatibility with Vietnamese/special chars.
"""

import csv
import logging
import os
from typing import Optional

import pandas as pd

import config

logger = logging.getLogger(__name__)


def load_existing_ids(filepath: str) -> set:
    """
    Read existing CSV and return set of job_ids already stored.
    Returns empty set if file doesn't exist or can't be read.
    """
    if not os.path.exists(filepath):
        return set()
    try:
        df = pd.read_csv(filepath, usecols=["job_id"], dtype=str)
        return set(df["job_id"].dropna())
    except Exception as exc:
        logger.warning("Could not read existing CSV %s: %s — treating as empty", filepath, exc)
        return set()


def write_jobs(jobs: list, filepath: str) -> int:
    """
    Append new jobs to CSV, skipping any whose job_id already exists.

    Args:
        jobs: List of job dicts (keys from config.OUTPUT_FIELDS).
        filepath: Path to output CSV file.

    Returns:
        Number of new rows written.
    """
    existing_ids = load_existing_ids(filepath)
    new_jobs = [j for j in jobs if str(j.get("job_id", "")) not in existing_ids]

    if not new_jobs:
        logger.info("No new jobs to write (all %d already in CSV)", len(jobs))
        return 0

    file_exists = os.path.exists(filepath)
    os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)

    mode = "a" if file_exists else "w"
    write_header = not file_exists

    # Flatten multiline text fields so Excel opens rows correctly.
    # Newlines inside quoted CSV cells confuse Excel's row parser.
    text_fields = {"description", "requirements"}
    flat_jobs = [
        {k: (v.replace("\n", " ").replace("\r", " ") if k in text_fields and isinstance(v, str) else v)
         for k, v in job.items()}
        for job in new_jobs
    ]

    with open(filepath, mode=mode, newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=config.OUTPUT_FIELDS,
            extrasaction="ignore",   # silently drop unexpected keys
        )
        if write_header:
            writer.writeheader()
        writer.writerows(flat_jobs)

    logger.info("Wrote %d new jobs to %s", len(new_jobs), filepath)
    return len(new_jobs)
