from collections import Counter
from dataclasses import dataclass, field


class ExtractionError(Exception):
    """The source cannot be read as a structurally valid batch."""


class InvalidRecord(ValueError):
    """One identifiable record violates its source contract."""


@dataclass(slots=True)
class Diagnostics:
    read: int = 0
    rejections: list[str] = field(default_factory=list)
    missing: Counter[str] = field(default_factory=Counter)

    @property
    def accepted(self) -> int:
        return self.read - len(self.rejections)


@dataclass(slots=True)
class Batch[T]:
    source: str
    filename: str
    records: T
    diagnostics: Diagnostics
    versions: tuple[str, ...] = ()
    member: str | None = None
