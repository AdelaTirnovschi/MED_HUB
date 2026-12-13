import csv
from pathlib import Path

from ..models.extraction import Batch, Diagnostics, ExtractionError, InvalidRecord
from ..models.tabular import EmaSubstanceName
from .tables import TextRow, columns

REQUIRED = ("#SMS_ID", "Substance_Name", "Is_Preferred_Name", "Language",
            "Substance_Domain", "Status")


def extract_ema(path: Path) -> Batch[list[EmaSubstanceName]]:

    report = Diagnostics()
    records = []
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            indexes = columns(next(reader, ()), REQUIRED)
            for number, values in enumerate(reader, 1):
                report.read += 1
                try:
                    if len(values) != len(indexes):
                        raise InvalidRecord(f"Expected {len(indexes)} columns, got {len(values)}")
                    row = TextRow(values, indexes, report)
                    flag = row.required("Is_Preferred_Name")
                    if flag not in ("True", "False"):
                        raise InvalidRecord("Is_Preferred_Name must be True or False")
                    records.append(EmaSubstanceName(
                        number, row.required("#SMS_ID"), row.required("Substance_Name"),
                        flag == "True", row.required("Language"), row.required("Substance_Domain"),
                        row.required("Status"), row.optional("Name_Source"),
                        row.optional("Substance_Type"), row.optional("Created_Date"),
                        row.optional("Last_Updated_Date"), row.optional("Parent_Substance"),
                        row.optional("Replacement_Substance"),
                    ))
                except InvalidRecord as exc:
                    report.rejections.append(f"CSV record {number}: {exc}")
    except (OSError, csv.Error, UnicodeError, ExtractionError) as exc:
        raise ExtractionError(f"EMA SMS {path.name}, after {report.read} records: {exc}") from exc
    if not report.read:
        raise ExtractionError(f"EMA SMS {path.name}: no data records")
    return Batch("EMA SMS", path.name, records, report)
