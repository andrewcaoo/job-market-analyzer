"""
run-enrichment-pipeline.py — Single entry point for the full enrichment pipeline.

Steps:
  1. rule-based-enricher  → adds seniority_level, continent
  2. ai-extractor         → adds skills, salary_min/max_usd, yoe_min_extracted
  3. analysis-report-generator → writes output/analysis-report.md

Usage:
    python src/enricher/run-enrichment-pipeline.py              # full run
    python src/enricher/run-enrichment-pipeline.py --limit 5    # AI step: first 5 rows only
    python src/enricher/run-enrichment-pipeline.py --skip-ai    # rule-based + report only
    python src/enricher/run-enrichment-pipeline.py --skip-report  # no report generation
"""

import argparse
import io
import os
import sys
import time
from pathlib import Path

# Ensure UTF-8 output on Windows terminals
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# Validate required inputs early
INPUT_CSV = ROOT / "output" / "linkedin-de-jobs.csv"


def run_module(module_name: str, file_path: Path, argv: list = None) -> None:
    """Load and run a module's main(), suppressing its stdout."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    mod = importlib.util.module_from_spec(spec)
    orig_argv = sys.argv
    orig_stdout = sys.stdout
    sys.argv = [str(file_path)] + (argv or [])
    sys.stdout = io.StringIO()  # suppress sub-module prints
    try:
        spec.loader.exec_module(mod)
        mod.main()
    finally:
        sys.stdout = orig_stdout
        sys.argv = orig_argv


def main() -> None:
    parser = argparse.ArgumentParser(description="LinkedIn DE jobs enrichment pipeline.")
    parser.add_argument("--limit", type=int, default=None,
                        help="Limit AI extractor to first N uncached rows (test mode)")
    parser.add_argument("--skip-ai", action="store_true",
                        help="Skip AI extraction step (use cached data only)")
    parser.add_argument("--skip-report", action="store_true",
                        help="Skip report generation step")
    args = parser.parse_args()

    # Pre-flight checks
    if not INPUT_CSV.exists():
        print(f"ERROR: {INPUT_CSV} not found", file=sys.stderr)
        sys.exit(1)

    if not args.skip_ai:
        from dotenv import load_dotenv
        load_dotenv()
        api_key = (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN", "")).strip()
        if not api_key:
            print("ERROR: ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN not set — add to .env or set as env var", file=sys.stderr)
            sys.exit(1)

    print("=" * 55)
    print(" LinkedIn DE Jobs Enrichment Pipeline")
    print("=" * 55)

    # ── Step 1: Rule-based enrichment ─────────────────────────────
    print("\n[1/3] Rule-based enrichment (seniority + continent)...", end="", flush=True)
    t0 = time.time()
    try:
        run_module("rule_based_enricher", ROOT / "src" / "enricher" / "rule-based-enricher.py")
        print(f" Done ({time.time()-t0:.1f}s)")
    except SystemExit as e:
        if e.code != 0:
            print(f"\nERROR: rule-based-enricher failed", file=sys.stderr)
            sys.exit(1)
    except Exception as e:
        print(f"\nERROR: rule-based-enricher failed — {e}", file=sys.stderr)
        sys.exit(1)

    # ── Step 2: AI extraction ──────────────────────────────────────
    if args.skip_ai:
        print("\n[2/3] AI extraction  SKIPPED (--skip-ai)")
    else:
        limit_note = f" (--limit {args.limit})" if args.limit else ""
        print(f"\n[2/3] AI extraction (skills + salary + yoe_min){limit_note}...")
        t0 = time.time()
        try:
            ai_argv = ["--limit", str(args.limit)] if args.limit else []
            run_module("ai_extractor", ROOT / "src" / "enricher" / "ai-extractor.py", ai_argv)
            print(f" Done ({time.time()-t0:.1f}s)")
        except SystemExit as e:
            if e.code != 0:
                print(f"\nERROR: ai-extractor failed", file=sys.stderr)
                sys.exit(1)
        except Exception as e:
            print(f"\nERROR: ai-extractor failed — {e}", file=sys.stderr)
            sys.exit(1)

    # ── Step 3: Analysis report ────────────────────────────────────
    if args.skip_report:
        print("\n[3/3] Report generation  SKIPPED (--skip-report)")
    else:
        print(f"\n[3/3] Generating analysis report...", end="", flush=True)
        t0 = time.time()
        try:
            run_module("analysis_report_generator",
                       ROOT / "src" / "enricher" / "analysis-report-generator.py")
            print(f" Done ({time.time()-t0:.1f}s)")
        except SystemExit as e:
            if e.code != 0:
                print(f"\nERROR: analysis-report-generator failed", file=sys.stderr)
                sys.exit(1)
        except Exception as e:
            print(f"\nERROR: analysis-report-generator failed — {e}", file=sys.stderr)
            sys.exit(1)

    # ── Summary ────────────────────────────────────────────────────
    enriched_csv = ROOT / "output" / "linkedin-de-jobs-enriched.csv"
    report_md = ROOT / "output" / "analysis-report.md"
    cache_json = ROOT / "output" / "cache" / "ai-cache.json"

    cache_hits = 0
    if cache_json.exists():
        import json
        try:
            cache = json.loads(cache_json.read_text(encoding="utf-8"))
            cache_hits = len(cache)
        except Exception:
            pass

    print("\n" + "=" * 55)
    print(" Pipeline complete")
    print("=" * 55)
    print(f"  Enriched CSV   : {enriched_csv.relative_to(ROOT)}")
    if not args.skip_report:
        print(f"  Analysis report: {report_md.relative_to(ROOT)}")
    print(f"  AI cache hits  : {cache_hits}/272")
    print()


if __name__ == "__main__":
    main()
