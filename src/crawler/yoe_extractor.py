"""
yoe_extractor.py — Extract years of experience (YOE) from job description text.

Returns both a numeric minimum (yoe_min) and the raw matched string (yoe_raw).
Strips HTML tags before matching. Falls back to None if no pattern matches.
"""

import re
from typing import Optional

from bs4 import BeautifulSoup

# Ordered patterns — first match wins.
# Each pattern must have exactly one capture group for the minimum year value.
_PATTERNS: list[tuple[str, re.Pattern]] = [
    # "3+ years", "3+ yrs of experience"
    ("plus", re.compile(
        r'(\d+)\s*\+\s*(?:years?|yrs?)(?:\s*of\s*experience)?',
        re.IGNORECASE,
    )),
    # "3 to 5 years", "3-5 years", "3–5 years experience"
    ("range", re.compile(
        r'(\d+)\s*(?:to|-|–)\s*\d+\s*(?:years?|yrs?)(?:\s*of\s*experience)?',
        re.IGNORECASE,
    )),
    # "minimum 3 years", "min. 3 years", "at least 4 years"
    ("minimum", re.compile(
        r'(?:minimum|min\.?|at\s+least)\s+(\d+)\s*(?:years?|yrs?)',
        re.IGNORECASE,
    )),
    # "experience of 3 years"
    ("exp_of", re.compile(
        r'experience\s+of\s+(\d+)\s*(?:years?|yrs?)',
        re.IGNORECASE,
    )),
    # "3 years of experience", "3 years experience", "3 yrs experience"
    ("plain", re.compile(
        r'(\d+)\s*(?:years?|yrs?)\s*(?:of\s*)?experience',
        re.IGNORECASE,
    )),
]


def _strip_html(text: str) -> str:
    """Remove HTML tags from text using BeautifulSoup."""
    # Always parse — BeautifulSoup is cheap on plain text and avoids
    # false positives from strings like "salary < 5000 > 3000"
    return BeautifulSoup(text, "lxml").get_text(separator=" ")


def extract_yoe(text: str) -> dict:
    """
    Extract years of experience from job text.

    Args:
        text: Combined description + requirements text (may contain HTML).

    Returns:
        {"yoe_min": int | None, "yoe_raw": str | None}
        yoe_min: lowest year number from first matching pattern.
        yoe_raw: full matched substring for context.
    """
    clean = _strip_html(text)

    for _name, pattern in _PATTERNS:
        match = pattern.search(clean)
        if match:
            return {
                "yoe_min": int(match.group(1)),
                "yoe_raw": match.group(0).strip(),
            }

    return {"yoe_min": None, "yoe_raw": None}
