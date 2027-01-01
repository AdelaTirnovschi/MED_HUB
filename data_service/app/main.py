import argparse
import sys
from pathlib import Path

from .config import source_paths
from .models.extraction import ExtractionError
from .pipeline.orchestrator import run_extraction
from .report import summary


def main(argv: list[str] | None = None) -> int:

    parser = argparse.ArgumentParser(description="Extract the three local MedHub sources.")
    parser.add_argument("--datasets-dir", type=Path)
    parser.add_argument("--anmdmr", type=Path)
    parser.add_argument("--ema", type=Path)
    parser.add_argument("--fest", type=Path)
    parser.add_argument("--stage", choices=("extract", "match", "interactions", "translate", "load"),
                        default="extract")
    args = parser.parse_args(argv)
    config = source_paths(args.datasets_dir, anmdmr=args.anmdmr, ema=args.ema, fest=args.fest)
    if args.stage != "extract":
        from .pipeline.etl import pipeline
        import psycopg
        from .persistence import Busy, Unavailable

        try:
            report = pipeline(config, args.stage)
        except (Busy, Unavailable, psycopg.Error, OSError) as exc:
            code = "import_in_progress" if isinstance(exc, Busy) else "database_unavailable"
            print("load", code, file=sys.stderr)
            return 2
        print(report["run_id"], report["status"], report.get("version"), report.get("result", report.get("error")))
        if "matching" in report:
            print("accepted", report["matching"]["accepted_rows"], "rejected", report["matching"]["rejected_rows"])
        if "interactions" in report:
            print("rules", report["interactions"]["counts"].get("relevant", 0))
        if "translations" in report:
            stats = report["translations"]
            print("translations", stats["statuses"])
            print("requests", stats["requests"], "characters", stats["characters"],
                  "limit", stats["character_limit"], "deferred", stats["deferred"])
        return int(report["status"] != "succeeded")
    try:
        result = run_extraction(config)
    except ExtractionError as exc:
        print(f"Extraction failed: {exc}", file=sys.stderr)
        return 2
    print(summary(result))
    return 0 if result.complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
