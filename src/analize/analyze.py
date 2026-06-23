"""
analyze.py — Rank and display top N LinkedIn jobs.

Default sort: applicant_count DESC, yoe_min ASC, salary_min ASC.

Usage:
    python analyze.py                          # top 20 from default output CSV
    python analyze.py --input custom-output.csv
    python analyze.py --top 10
"""

import argparse
import re
import sys

import pandas as pd

# Ensure UTF-8 output on Windows terminals
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

import config


def parse_applicant_count(val: str) -> int:
    """Convert applicant_count text to a sortable integer.

    Examples:
        'Over 200 applicants'            -> 200
        'Be among the first 25 applicants' -> 25
        '108 applicants'                 -> 108
    """
    if pd.isna(val) or not isinstance(val, str):
        return 0
    numbers = re.findall(r"\d+", val)
    return int(numbers[0]) if numbers else 0


def parse_salary_min(val: str) -> float:
    """Extract the lower bound of a salary range as a float.

    Strips currency symbols and commas, returns 0.0 when unparseable.
    Example: '$120,000.00/yr - $160,000.00/yr' -> 120000.0
    """
    if pd.isna(val) or not isinstance(val, str):
        return 0.0
    # Remove currency symbols and commas, then grab all numeric tokens
    cleaned = re.sub(r"[^\d.,\-\s/]", "", val)
    numbers = re.findall(r"[\d,]+(?:\.\d+)?", cleaned)
    if not numbers:
        return 0.0
    return float(numbers[0].replace(",", ""))


def load_and_rank(input_file: str, top_n: int) -> pd.DataFrame:
    df = pd.read_csv(input_file, encoding="utf-8-sig", dtype=str)

    df["_applicants"] = df["applicant_count"].apply(parse_applicant_count)
    df["_yoe_min"] = pd.to_numeric(df["yoe_min"], errors="coerce").fillna(0)
    df["_salary_min"] = df["salary_range"].apply(parse_salary_min)

    ranked = (
        df.sort_values(
            by=["_applicants", "_yoe_min", "_salary_min"],
            ascending=[True, True, True],
        )
        .head(top_n)
        .reset_index(drop=True)
    )

    return ranked


def display(df: pd.DataFrame) -> None:
    display_cols = [
        "job_id", "company_name", "role", "location",
        "applicant_count", "yoe_min", "salary_range", "job_url",
    ]
    cols = [c for c in display_cols if c in df.columns]
    out = df[cols].copy()
    out.index += 1  # 1-based rank

    # Truncate long strings for terminal readability
    for col in ("role", "company_name", "location"):
        if col in out.columns:
            out[col] = out[col].str.slice(0, 40)

    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 200)
    pd.set_option("display.max_colwidth", 45)
    print(out.to_string())


def main() -> None:
    parser = argparse.ArgumentParser(description="Rank LinkedIn jobs from CSV.")
    parser.add_argument("--input", default=config.OUTPUT_FILE, help="Input CSV path")
    parser.add_argument("--top", type=int, default=20, help="Number of jobs to show")
    args = parser.parse_args()

    ranked = load_and_rank(args.input, args.top)

    print(f"\nTop {args.top} jobs - sorted by: applicants ASC, yoe ASC, salary ASC\n")
    display(ranked)
    print()


if __name__ == "__main__":
    main()
