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
    args = parser.parse_args(argv)
    config = source_paths(args.datasets_dir, anmdmr=args.anmdmr, ema=args.ema, fest=args.fest)
    try:
        result = run_extraction(config)
    except ExtractionError as exc:
        print(f"Extraction failed: {exc}", file=sys.stderr)
        return 2
    print(summary(result))
    return 0 if result.complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
