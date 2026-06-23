"""
analysis-report-generator.py — Generate output/analysis-report.md from enriched CSV.

Answers 4 market questions:
  1. Job popularity (applicant count buckets)
  2. Salary analysis by seniority
  3. Top required skills
  4. Market geography (continent + top countries)

Input:  output/linkedin-de-jobs-enriched.csv
Output: output/analysis-report.md

Usage:
    python src/enricher/analysis-report-generator.py
"""

import re
import sys
from datetime import date
from pathlib import Path

# Ensure UTF-8 output on Windows terminals
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
INPUT_CSV = ROOT / "output" / "linkedin-de-jobs-enriched.csv"
OUTPUT_MD = ROOT / "output" / "analysis-report.md"


# ── Helpers ────────────────────────────────────────────────────────────────────

def bar(count: int, max_count: int, width: int = 30) -> str:
    filled = int(count / max_count * width) if max_count else 0
    return "█" * filled + "░" * (width - filled)


def parse_applicant_count(val: str) -> int:
    """Convert applicant_count text to integer."""
    if pd.isna(val) or not isinstance(val, str):
        return 0
    numbers = re.findall(r"\d+", val)
    return int(numbers[0]) if numbers else 0


def bucket_applicants(count: int) -> str:
    if count < 25:
        return "Low (<25)"
    elif count <= 100:
        return "Medium (25–100)"
    elif count <= 200:
        return "High (100–200)"
    else:
        return "Very High (200+)"


# ── Section builders ───────────────────────────────────────────────────────────

def section_job_popularity(df: pd.DataFrame) -> str:
    df = df.copy()
    df["_applicants"] = df["applicant_count"].apply(parse_applicant_count)
    df["_bucket"] = df["_applicants"].apply(bucket_applicants)

    bucket_order = ["Low (<25)", "Medium (25–100)", "High (100–200)", "Very High (200+)"]
    counts = df["_bucket"].value_counts().reindex(bucket_order, fill_value=0)
    max_c = counts.max()

    lines = ["## 1. Job Popularity (Applicant Count)\n"]
    lines.append(f"Total jobs: **{len(df)}**\n")
    lines.append("| Bucket | Count | % | Bar |")
    lines.append("|--------|-------|---|-----|")
    for bucket, cnt in counts.items():
        pct = cnt / len(df) * 100
        lines.append(f"| {bucket} | {cnt} | {pct:.1f}% | `{bar(cnt, max_c)}` |")

    # Breakdown by seniority
    if "seniority_level" in df.columns:
        lines.append("\n### By Seniority Level\n")
        pivot = pd.crosstab(df["_bucket"], df["seniority_level"])
        pivot = pivot.reindex(bucket_order, fill_value=0)
        cols = list(pivot.columns)
        header = "| Bucket | " + " | ".join(cols) + " |"
        sep = "|--------|" + "|".join(["-------"] * len(cols)) + "|"
        lines.append(header)
        lines.append(sep)
        for row_label, row_data in pivot.iterrows():
            vals = " | ".join(str(row_data[c]) for c in cols)
            lines.append(f"| {row_label} | {vals} |")

    return "\n".join(lines)


def section_salary(df: pd.DataFrame) -> str:
    lines = ["## 2. Salary Analysis\n"]

    if "salary_min_usd" not in df.columns:
        lines.append("_No salary data available (run ai-extractor.py first)._")
        return "\n".join(lines)

    df = df.copy()
    df["salary_min_usd"] = pd.to_numeric(df["salary_min_usd"], errors="coerce")
    df["salary_max_usd"] = pd.to_numeric(df["salary_max_usd"], errors="coerce")

    has_salary = df["salary_min_usd"].notna()
    sal_df = df[has_salary]
    lines.append(f"Data coverage: **{len(sal_df)}/{len(df)}** rows have USD salary data\n")

    if len(sal_df) == 0:
        lines.append("_No USD salary data found._")
        return "\n".join(lines)

    # By seniority
    if "seniority_level" in sal_df.columns:
        lines.append("### USD Salary by Seniority Level\n")
        lines.append("| Seniority | Median ($) | Min ($) | Max ($) | Count |")
        lines.append("|-----------|-----------|---------|---------|-------|")
        for lvl, grp in sal_df.groupby("seniority_level"):
            med = int(grp["salary_min_usd"].median())
            mn = int(grp["salary_min_usd"].min())
            mx = int(grp["salary_max_usd"].max()) if grp["salary_max_usd"].notna().any() else int(grp["salary_min_usd"].max())
            cnt = len(grp)
            lines.append(f"| {lvl} | {med:,} | {mn:,} | {mx:,} | {cnt} |")

    # Non-USD currencies
    if "currency" in df.columns:
        non_usd = df[df["currency"].notna() & (df["currency"].str.upper() != "USD")]
        if len(non_usd) > 0:
            lines.append("\n### Non-USD Currencies (count only, no conversion)\n")
            for cur, cnt in non_usd["currency"].value_counts().items():
                lines.append(f"- {cur}: {cnt} jobs")

    return "\n".join(lines)


def section_skills(df: pd.DataFrame) -> str:
    lines = ["## 3. Top Required Skills\n"]

    if "skills" not in df.columns or df["skills"].isna().all():
        lines.append("_No skills data available (run ai-extractor.py first)._")
        return "\n".join(lines)

    # Explode pipe-separated skills
    skills_series = (
        df["skills"]
        .dropna()
        .str.split("|")
        .explode()
        .str.strip()
        .str.lower()
        .replace("", pd.NA)
        .dropna()
    )
    total_jobs = len(df)
    skill_counts = skills_series.value_counts()
    top25 = skill_counts.head(25)

    lines.append(f"Skills extracted from **{df['skills'].notna().sum()}/{total_jobs}** jobs\n")
    lines.append("| Rank | Skill | Count | % of Jobs |")
    lines.append("|------|-------|-------|-----------|")
    for rank, (skill, cnt) in enumerate(top25.items(), 1):
        pct = cnt / total_jobs * 100
        lines.append(f"| {rank} | {skill} | {cnt} | {pct:.1f}% |")

    # ASCII bar chart for top 10
    top10 = skill_counts.head(10)
    max_c = top10.max()
    lines.append("\n### Top 10 Skills — Frequency\n")
    lines.append("```")
    for skill, cnt in top10.items():
        b = bar(cnt, max_c, width=25)
        lines.append(f"{skill:20s} {b} {cnt}")
    lines.append("```")

    return "\n".join(lines)


def section_geography(df: pd.DataFrame) -> str:
    lines = ["## 4. Market Geography\n"]

    # Continent breakdown
    if "continent" in df.columns:
        cont_counts = df["continent"].value_counts()
        max_c = cont_counts.max()
        lines.append("### Jobs by Continent\n")
        lines.append("| Continent | Count | % | Bar |")
        lines.append("|-----------|-------|---|-----|")
        for cont, cnt in cont_counts.items():
            pct = cnt / len(df) * 100
            lines.append(f"| {cont} | {cnt} | {pct:.1f}% | `{bar(cnt, max_c)}` |")

        lines.append("\n```")
        for cont, cnt in cont_counts.items():
            b = bar(cnt, max_c, width=25)
            lines.append(f"{cont:15s} {b} {cnt}")
        lines.append("```")

    # Top 15 locations
    if "location" in df.columns:
        loc_counts = df["location"].value_counts().head(15)
        lines.append("\n### Top 15 Locations\n")
        lines.append("| Location | Count |")
        lines.append("|----------|-------|")
        for loc, cnt in loc_counts.items():
            lines.append(f"| {loc} | {cnt} |")

    return "\n".join(lines)


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    if not INPUT_CSV.exists():
        print(f"ERROR: {INPUT_CSV} not found — run rule-based-enricher.py first", file=sys.stderr)
        sys.exit(1)

    df = pd.read_csv(INPUT_CSV, encoding="utf-8-sig", dtype=str)
    print(f"Loaded {len(df)} rows from {INPUT_CSV.name}")

    today = date.today().isoformat()
    sections = [
        f"# LinkedIn Data Engineer Jobs — Market Analysis Report",
        f"_Generated: {today} | Source: {INPUT_CSV.name} ({len(df)} jobs)_\n",
        "---\n",
        section_job_popularity(df),
        "\n---\n",
        section_salary(df),
        "\n---\n",
        section_skills(df),
        "\n---\n",
        section_geography(df),
    ]

    report = "\n".join(sections)
    OUTPUT_MD.write_text(report, encoding="utf-8")
    print(f"Report saved → {OUTPUT_MD.name}")


if __name__ == "__main__":
    main()
