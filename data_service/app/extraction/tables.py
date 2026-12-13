from collections.abc import Sequence

from ..models.extraction import Diagnostics, ExtractionError, InvalidRecord


def columns(header: Sequence[object], required: tuple[str, ...]) -> dict[str, int]:

    indexes: dict[str, int] = {}
    repeated = set()
    for index, label in enumerate(header):
        if not isinstance(label, str) or not label.strip():
            raise ExtractionError("Empty or non-text column label")
        if label in indexes:
            repeated.add(label)
        indexes[label] = index
    absent = [name for name in required if name not in indexes]
    if absent or repeated:
        raise ExtractionError(f"Invalid header: missing={absent}, repeated={sorted(repeated)}")
    return indexes


class TextRow:
    def __init__(self, values: Sequence[object], indexes: dict[str, int],
                 report: Diagnostics) -> None:
        self.values = values
        self.indexes = indexes
        self.report = report

    def optional(self, name: str) -> str | None:
        index = self.indexes.get(name)
        value = self.values[index] if index is not None else None
        if value is None or isinstance(value, str) and not value.strip():
            self.report.missing[name] += 1
            return None
        if not isinstance(value, str):
            raise InvalidRecord(f"{name}: expected text, got {type(value).__name__}")
        return value

    def required(self, name: str) -> str:
        value = self.optional(name)
        if value is None:
            raise InvalidRecord(f"Missing {name}")
        return value
