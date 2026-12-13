from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ExtractionConfig:
    anmdmr: Path
    ema: Path
    fest: Path


def source_paths(directory: Path | None = None, *, anmdmr: Path | None = None,
                 ema: Path | None = None, fest: Path | None = None) -> ExtractionConfig:

    if directory is None:
        directory = Path(__file__).resolve().parents[1] / "datasets"

    return ExtractionConfig(
        anmdmr or directory / "nomenclator.xlsx",
        ema or directory / "sms-substances-list.csv",
        fest or directory / "fest251.zip",
    )
