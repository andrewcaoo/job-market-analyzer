"""
test_yoe_extractor.py — Unit tests for src/yoe_extractor.py
"""

import pytest
from src.yoe_extractor import extract_yoe


def test_plus_pattern():
    result = extract_yoe("5+ years of experience required")
    assert result["yoe_min"] == 5
    assert "5+" in result["yoe_raw"]


def test_range_dash_pattern():
    result = extract_yoe("3-5 years experience preferred")
    assert result["yoe_min"] == 3
    assert "3-5" in result["yoe_raw"]


def test_range_to_pattern():
    result = extract_yoe("2 to 4 years of experience")
    assert result["yoe_min"] == 2


def test_range_endash_pattern():
    result = extract_yoe("4–6 years experience")
    assert result["yoe_min"] == 4


def test_minimum_pattern():
    result = extract_yoe("minimum 2 years in data engineering")
    assert result["yoe_min"] == 2


def test_at_least_pattern():
    result = extract_yoe("at least 4 years of experience with Spark")
    assert result["yoe_min"] == 4


def test_min_abbreviation_pattern():
    result = extract_yoe("min. 3 years experience")
    assert result["yoe_min"] == 3


def test_experience_of_pattern():
    result = extract_yoe("experience of 6 years in data pipelines")
    assert result["yoe_min"] == 6


def test_plain_pattern():
    result = extract_yoe("3 years experience with Python")
    assert result["yoe_min"] == 3


def test_no_match_returns_none():
    result = extract_yoe("Fresh graduates are welcome to apply")
    assert result == {"yoe_min": None, "yoe_raw": None}


def test_case_insensitive():
    result = extract_yoe("3 YEARS OF EXPERIENCE")
    assert result["yoe_min"] == 3


def test_html_stripped():
    result = extract_yoe("<p><strong>5+ years</strong> of experience</p>")
    assert result["yoe_min"] == 5


def test_first_match_wins():
    # "5+ years" (plus pattern) appears before "3 years experience" (plain)
    result = extract_yoe("5+ years of experience; 3 years experience with SQL")
    assert result["yoe_min"] == 5


def test_yoe_raw_is_string():
    result = extract_yoe("7+ years experience")
    assert isinstance(result["yoe_raw"], str)
    assert len(result["yoe_raw"]) > 0


def test_empty_string():
    result = extract_yoe("")
    assert result == {"yoe_min": None, "yoe_raw": None}
