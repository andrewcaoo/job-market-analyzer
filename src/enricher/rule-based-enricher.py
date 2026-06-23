"""
rule-based-enricher.py — Add seniority_level + continent columns to LinkedIn jobs CSV.

Input:  output/linkedin-de-jobs.csv
Output: output/linkedin-de-jobs-enriched.csv

Usage:
    python src/enricher/rule-based-enricher.py
"""

import re
import sys
from pathlib import Path

# Ensure UTF-8 output on Windows terminals
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd

# ── Paths ──────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parents[2]
INPUT_CSV = ROOT / "output" / "linkedin-de-jobs.csv"
OUTPUT_CSV = ROOT / "output" / "linkedin-de-jobs-enriched.csv"

# ── Seniority rules (first match wins) ────────────────────────────────────────
SENIORITY_RULES = [
    (re.compile(r"\b(lead|manager|director|head|vp|principal)\b"), "lead"),
    (re.compile(r"\b(senior|sr\.?|staff|l[4-9])\b"), "senior"),
    (re.compile(r"\b(junior|jr\.?|entry|associate|graduate|intern|l1)\b"), "junior"),
    (re.compile(r"\b(l[23]|mid|middle)\b"), "mid"),
]
DEFAULT_SENIORITY = "mid"


def classify_seniority(role: str) -> str:
    text = str(role).lower()
    for pattern, label in SENIORITY_RULES:
        if pattern.search(text):
            return label
    return DEFAULT_SENIORITY


# ── Continent keyword map ──────────────────────────────────────────────────────
CONTINENT_MAP = {
    "North America": [
        "united states", "canada", "mexico",
        # US state abbreviations and common city patterns
        ", al", ", ak", ", az", ", ar", ", ca", ", co", ", ct", ", de", ", fl",
        ", ga", ", hi", ", id", ", il", ", in", ", ia", ", ks", ", ky", ", la",
        ", me", ", md", ", ma", ", mi", ", mn", ", ms", ", mo", ", mt", ", ne",
        ", nv", ", nh", ", nj", ", nm", ", ny", ", nc", ", nd", ", oh", ", ok",
        ", or", ", pa", ", ri", ", sc", ", sd", ", tn", ", tx", ", ut", ", vt",
        ", va", ", wa", ", wv", ", wi", ", wy", ", dc",
    ],
    "South America": ["brazil", "argentina", "colombia", "uruguay", "chile", "peru", "venezuela"],
    "Europe": [
        "united kingdom", "germany", "france", "spain", "portugal", "netherlands",
        "italy", "sweden", "norway", "denmark", "poland", "ireland", "switzerland",
        "belgium", "austria", "czechia", "romania", "ukraine", "finland",
        "european union",
    ],
    "Asia": [
        "india", "china", "japan", "singapore", "vietnam", "philippines",
        "indonesia", "malaysia", "thailand", "south korea", "taiwan", "pakistan",
        "mumbai", "bangalore", "delhi", "hyderabad", "chennai", "pune",
    ],
    "Middle East": ["israel", "uae", "dubai", "saudi", "turkey", "egypt"],
    "Africa": ["nigeria", "south africa", "kenya", "ghana", "morocco", "tunisia"],
    "Oceania": ["australia", "new zealand"],
    "Latin America": ["costa rica", "panama", "ecuador", "bolivia"],
}


def classify_continent(location: str) -> str:
    text = str(location).lower()
    for continent, keywords in CONTINENT_MAP.items():
        if any(kw in text for kw in keywords):
            return continent
    return "Unknown"


def main() -> None:
    if not INPUT_CSV.exists():
        print(f"ERROR: {INPUT_CSV} not found", file=sys.stderr)
        sys.exit(1)

    df = pd.read_csv(INPUT_CSV, encoding="utf-8-sig", dtype=str)
    print(f"Loaded {len(df)} rows from {INPUT_CSV.name}")

    df["seniority_level"] = df["role"].apply(classify_seniority)
    df["continent"] = df["location"].apply(classify_continent)

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"Saved enriched CSV → {OUTPUT_CSV.name}")

    # Summary
    print("\nSeniority distribution:")
    for level, count in df["seniority_level"].value_counts().items():
        print(f"  {level:10s}: {count}")

    print("\nContinent distribution:")
    for cont, count in df["continent"].value_counts().items():
        print(f"  {cont:15s}: {count}")

    unknown = (df["continent"] == "Unknown").sum()
    pct = unknown / len(df) * 100
    print(f"\nUnknown continent: {unknown}/{len(df)} ({pct:.1f}%)")
    if pct > 15:
        print("WARNING: >15% unknown continent — consider expanding CONTINENT_MAP")


if __name__ == "__main__":
    main()
