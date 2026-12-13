from dataclasses import dataclass

from ..config import ExtractionConfig
from ..extraction.anmdmr import extract_anmdmr
from ..extraction.ema import extract_ema
from ..extraction.fest import extract_fest
from ..models.extraction import Batch
from ..models.fest import FestCatalog
from ..models.tabular import AnmdmrMedication, EmaSubstanceName


@dataclass(slots=True)
class ExtractionResult:
    anmdmr: Batch[list[AnmdmrMedication]]
    ema: Batch[list[EmaSubstanceName]]
    fest: Batch[FestCatalog]

    @property
    def complete(self) -> bool:
        return not any(b.diagnostics.rejections for b in (self.anmdmr, self.ema, self.fest))


def run_extraction(config: ExtractionConfig) -> ExtractionResult:
    """Collect three independent batches in source order. Fatal errors propagate."""
    return ExtractionResult(
        extract_anmdmr(config.anmdmr), extract_ema(config.ema), extract_fest(config.fest),
    )
