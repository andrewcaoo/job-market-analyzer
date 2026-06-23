"""
test_csv_writer.py — Unit tests for src/csv_writer.py
"""

import csv
import os

import pytest

from src.csv_writer import load_existing_ids, write_jobs
import config


# Minimal job fixture matching OUTPUT_FIELDS
def make_job(job_id: str, company: str = "Acme") -> dict:
    return {
        "job_id": job_id,
        "company_name": company,
        "role": "Data Engineer",
        "description": "Build pipelines",
        "requirements": "Python, SQL",
        "yoe_min": 3,
        "yoe_raw": "3+ years",
        "job_url": f"https://linkedin.com/jobs/view/{job_id}/",
        "posted_date": "2026-05-03",
        "location": "Vietnam",
        "salary_range": "",
        "applicant_count": "42 applicants",
    }


def test_write_new_file(tmp_path):
    filepath = str(tmp_path / "jobs.csv")
    jobs = [make_job("1"), make_job("2")]
    written = write_jobs(jobs, filepath)
    assert written == 2
    assert os.path.exists(filepath)
    with open(filepath, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert rows[0]["job_id"] == "1"


def test_append_no_duplicates(tmp_path):
    filepath = str(tmp_path / "jobs.csv")
    write_jobs([make_job("1"), make_job("2")], filepath)
    written = write_jobs([make_job("3"), make_job("4")], filepath)
    assert written == 2
    with open(filepath, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 4


def test_skip_all_duplicates(tmp_path):
    filepath = str(tmp_path / "jobs.csv")
    jobs = [make_job("1"), make_job("2")]
    write_jobs(jobs, filepath)
    written = write_jobs(jobs, filepath)  # same jobs again
    assert written == 0
    with open(filepath, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2  # no duplicates added


def test_partial_duplicates(tmp_path):
    filepath = str(tmp_path / "jobs.csv")
    write_jobs([make_job("1"), make_job("2")], filepath)
    written = write_jobs([make_job("2"), make_job("3")], filepath)
    assert written == 1  # only job "3" is new
    with open(filepath, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3


def test_load_existing_ids_missing_file(tmp_path):
    filepath = str(tmp_path / "nonexistent.csv")
    ids = load_existing_ids(filepath)
    assert ids == set()


def test_load_existing_ids_populated(tmp_path):
    filepath = str(tmp_path / "jobs.csv")
    write_jobs([make_job("10"), make_job("20"), make_job("30")], filepath)
    ids = load_existing_ids(filepath)
    assert ids == {"10", "20", "30"}


def test_encoding_utf8sig(tmp_path):
    """Output file must start with UTF-8 BOM for Excel compatibility."""
    filepath = str(tmp_path / "jobs.csv")
    write_jobs([make_job("1")], filepath)
    with open(filepath, "rb") as f:
        bom = f.read(3)
    assert bom == b"\xef\xbb\xbf", "File must start with UTF-8 BOM (utf-8-sig)"


def test_vietnamese_chars(tmp_path):
    """Special/Vietnamese characters must round-trip correctly."""
    filepath = str(tmp_path / "jobs.csv")
    job = make_job("99", company="Công ty TNHH Dữ Liệu")
    write_jobs([job], filepath)
    with open(filepath, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["company_name"] == "Công ty TNHH Dữ Liệu"


def test_extra_keys_ignored(tmp_path):
    """Jobs with extra keys not in OUTPUT_FIELDS should not raise errors."""
    filepath = str(tmp_path / "jobs.csv")
    job = make_job("5")
    job["unexpected_field"] = "should be ignored"
    written = write_jobs([job], filepath)
    assert written == 1


def test_empty_jobs_list(tmp_path):
    filepath = str(tmp_path / "jobs.csv")
    written = write_jobs([], filepath)
    assert written == 0
    assert not os.path.exists(filepath)
