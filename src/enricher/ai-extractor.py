"""
ai-extractor.py — Extract skills, salary, yoe_min from job descriptions via Claude Haiku.

Uses async concurrent requests (default 10 workers) for ~10x speedup over sequential.

Reads:  output/linkedin-de-jobs-enriched.csv
Cache:  output/cache/ai-cache.json  (keyed by job_id, crash-safe)
Output: output/linkedin-de-jobs-enriched.csv  (updated in-place, 5 new cols)

Usage:
    python src/enricher/ai-extractor.py                    # full run (10 workers)
    python src/enricher/ai-extractor.py --limit 5          # test: first 5 uncached rows
    python src/enricher/ai-extractor.py --workers 20       # higher concurrency
"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

# Ensure UTF-8 output on Windows terminals
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

# ── Paths ──────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parents[2]
INPUT_CSV = ROOT / "output" / "linkedin-de-jobs-enriched.csv"
CACHE_FILE = ROOT / "output" / "cache" / "ai-cache.json"

# ── API config ─────────────────────────────────────────────────────────────────
MODEL = "claude-haiku-4-5-20251001"
MAX_TOKENS = 256
DESCRIPTION_CHARS = 1500
REQUIREMENTS_CHARS = 2000
DEFAULT_WORKERS = 10    # concurrent async requests
CACHE_SAVE_EVERY = 20   # flush cache every N completions

PROMPT_TEMPLATE = """Extract from this Data Engineer job posting. Return ONLY valid JSON, no explanation.

Fields to extract:
- skills: array of technical tools/languages/platforms mentioned (e.g. Python, SQL, Spark, dbt, Airflow, Snowflake, Kafka)
- salary_min: integer (annual USD, null if not found or non-USD)
- salary_max: integer (annual USD, null if not found)
- currency: 3-letter ISO code (USD/EUR/GBP etc) or null
- yoe_min: minimum years of experience as integer (null if not found)

Requirements:
{requirements_text}

Description excerpt:
{description_excerpt}

JSON:"""


# ── Cache helpers (sync — only called from main thread) ───────────────────────

def load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("WARNING: cache file corrupt, starting fresh")
    return {}


def save_cache(cache: dict) -> None:
    CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


# ── Prompt / parse helpers ─────────────────────────────────────────────────────

def build_prompt(row: pd.Series) -> str:
    requirements = str(row.get("requirements", "") or "")[:REQUIREMENTS_CHARS]
    description = str(row.get("description", "") or "")[:DESCRIPTION_CHARS]
    return PROMPT_TEMPLATE.format(
        requirements_text=requirements,
        description_excerpt=description,
    )


def parse_response(text: str) -> dict:
    """Strip markdown fences then parse JSON. Raises json.JSONDecodeError on failure."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1] if lines[-1] == "```" else lines[1:])
    return json.loads(text)


def normalize_result(result: dict, job_id: str) -> dict:
    """Normalize raw API result into DataFrame-ready row."""
    skills_raw = result.get("skills", [])
    skills_str = "|".join(str(s).strip() for s in skills_raw if s) if isinstance(skills_raw, list) else str(skills_raw)

    currency = result.get("currency")
    sal_min = result.get("salary_min")
    sal_max = result.get("salary_max")
    is_usd = not currency or str(currency).upper() == "USD"

    return {
        "job_id": job_id,
        "skills": skills_str,
        "salary_min_usd": sal_min if is_usd else None,
        "salary_max_usd": sal_max if is_usd else None,
        "currency": currency,
        "yoe_min_extracted": result.get("yoe_min"),
    }


# ── Async worker ───────────────────────────────────────────────────────────────

async def fetch_one(
    client,
    sem: asyncio.Semaphore,
    row: pd.Series,
    cache: dict,
    lock: asyncio.Lock,
    counter: list,
    total: int,
) -> None:
    """Fetch AI extraction for one row, respecting concurrency semaphore."""
    job_id = str(row["job_id"])
    prompt = build_prompt(row)

    async with sem:
        for attempt in range(3):
            try:
                response = await client.messages.create(
                    model=MODEL,
                    max_tokens=MAX_TOKENS,
                    messages=[{"role": "user", "content": prompt}],
                )
                raw = response.content[0].text
                try:
                    result = parse_response(raw)
                except json.JSONDecodeError:
                    if attempt == 0:
                        prompt += "\n\nIMPORTANT: Return ONLY the raw JSON object, no markdown, no explanation."
                        continue
                    result = {"skills": [], "error": "parse_failed"}

            except Exception as exc:
                err_str = str(exc)
                if "429" in err_str or "rate" in err_str.lower():
                    await asyncio.sleep(60)
                    continue
                elif attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                else:
                    result = {"skills": [], "error": "api_failed"}

            break
        else:
            result = {"skills": [], "error": "unknown"}

    # Thread-safe cache update
    async with lock:
        cache[job_id] = result
        counter[0] += 1
        done = counter[0]
        if done % CACHE_SAVE_EVERY == 0:
            save_cache(cache)

    print(f"  [{done}/{total}] {job_id} — {str(row.get('role',''))[:45]}"
          + (" [ERROR]" if result.get("error") else ""))


# ── Main ───────────────────────────────────────────────────────────────────────

async def run_async(client, df: pd.DataFrame, cache: dict, limit: int | None, workers: int) -> dict:
    """Run async extraction with bounded concurrency. Returns updated cache."""
    to_process = df[~df["job_id"].isin(cache)].copy()
    if limit:
        to_process = to_process.head(limit)

    total = len(to_process)
    cache_hits = len(df) - len(df[~df["job_id"].isin(cache)])
    print(f"Rows to process: {total}  |  Cache hits: {cache_hits}  |  Workers: {workers}")

    if total == 0:
        return cache

    sem = asyncio.Semaphore(workers)
    lock = asyncio.Lock()
    counter = [0]  # mutable int shared across coroutines

    tasks = [
        fetch_one(client, sem, row, cache, lock, counter, total)
        for _, row in to_process.iterrows()
    ]
    await asyncio.gather(*tasks)

    save_cache(cache)  # final flush
    return cache


def main() -> None:
    parser = argparse.ArgumentParser(description="Async AI extractor for job CSV.")
    parser.add_argument("--limit", type=int, default=None, help="Max uncached rows to process")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Concurrent API requests (default: {DEFAULT_WORKERS})")
    args = parser.parse_args()

    api_key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")
    base_url = os.getenv("ANTHROPIC_BASE_URL")

    if not api_key:
        print("ERROR: ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN not set in environment or .env", file=sys.stderr)
        sys.exit(1)

    if not INPUT_CSV.exists():
        print(f"ERROR: {INPUT_CSV} not found — run rule-based-enricher.py first", file=sys.stderr)
        sys.exit(1)

    import anthropic
    client_kwargs = {"api_key": api_key}
    if base_url:
        client_kwargs["base_url"] = base_url
    client = anthropic.AsyncAnthropic(**client_kwargs)

    df = pd.read_csv(INPUT_CSV, encoding="utf-8-sig", dtype=str)
    print(f"Loaded {len(df)} rows")

    cache = load_cache()
    print(f"Cache: {len(cache)} entries loaded")

    t0 = time.time()
    cache = asyncio.run(run_async(client, df, cache, args.limit, args.workers))
    elapsed = time.time() - t0

    # Merge cache into DataFrame
    normalized = [normalize_result(cache[jid], jid) for jid in df["job_id"] if jid in cache]
    if normalized:
        cache_df = pd.DataFrame(normalized)
        ai_cols = ["skills", "salary_min_usd", "salary_max_usd", "currency", "yoe_min_extracted"]
        df = df.drop(columns=[c for c in ai_cols if c in df.columns], errors="ignore")
        df = pd.merge(df, cache_df, on="job_id", how="left")

    df.to_csv(INPUT_CSV, index=False, encoding="utf-8-sig")

    skills_filled = df["skills"].notna().sum() if "skills" in df.columns else 0
    failures = sum(1 for v in cache.values() if v.get("error"))
    processed = len([jid for jid in df["job_id"] if jid in cache])

    print(f"\nSaved → {INPUT_CSV.name}")
    print(f"\nStats:")
    print(f"  Elapsed                 : {elapsed:.1f}s")
    print(f"  Rows processed this run : {processed}")
    print(f"  Cache hits (skipped)    : {len(df) - processed}")
    print(f"  Failures                : {failures}")
    print(f"  Skills filled           : {skills_filled}/{len(df)} ({skills_filled/len(df)*100:.1f}%)")


if __name__ == "__main__":
    main()
