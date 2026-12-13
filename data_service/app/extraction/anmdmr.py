from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import BinaryIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from zlib import error as ZlibError

from lxml.etree import XMLSyntaxError
from openpyxl import Workbook, load_workbook
from openpyxl.cell.read_only import EmptyCell, ReadOnlyCell
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

from ..models.extraction import Batch, Diagnostics, ExtractionError, InvalidRecord
from ..models.tabular import AnmdmrMedication
from .tables import TextRow, columns

REQUIRED = ("Cod CIM", "Denumire comerciala", "DCI", "Forma farmaceutica",
            "Concentratie", "Cod ATC", "Data actualizare")
PACKAGING = ("Ambalaj", "Nr / data ambalaj APP")


DECODE_ERRORS = (KeyError, ValueError, IndexError, TypeError, RuntimeError)


def _open_workbook(stream: BinaryIO) -> Workbook:
    try:
        return load_workbook(stream, read_only=True)
    except DECODE_ERRORS as exc:
        raise ExtractionError(f"Cannot decode workbook: {exc}") from exc


def _rows(
    sheet: ReadOnlyWorksheet, min_row: int = 1,
) -> Iterator[tuple[ReadOnlyCell | EmptyCell, ...]]:
    try:
        yield from sheet.iter_rows(min_row=min_row)
    except DECODE_ERRORS as exc:
        raise ExtractionError(f"Cannot decode sheet {sheet.title}: {exc}") from exc


def select_sheet(workbook: Workbook) -> tuple[ReadOnlyWorksheet, dict[str, int]]:

    candidates = []
    for sheet in workbook.worksheets:
        sheet.reset_dimensions()
        header = tuple(cell.value for cell in next(_rows(sheet), ()))
        if len(workbook.worksheets) == 1 or set(REQUIRED).issubset(header):
            candidates.append((sheet, columns(header, REQUIRED)))
    if len(candidates) != 1:
        raise ExtractionError(f"Expected one compatible sheet, found {len(candidates)}")
    return candidates[0]


def extract_anmdmr(path: Path) -> Batch[list[AnmdmrMedication]]:

    report = Diagnostics()
    records = []
    dates = set()
    try:
        with path.open("rb") as stream, closing(_open_workbook(stream)) as book:
            sheet, indexes = select_sheet(book)
            selected = [indexes[key] for key in (*REQUIRED, *PACKAGING) if key in indexes]
            for number, cells in enumerate(_rows(sheet, min_row=2), 2):
                report.read += 1
                try:
                    if any(c.value is not None for c in cells[len(indexes):]):
                        raise InvalidRecord("Data outside the header")
                    if any(i < len(cells) and cells[i].data_type in {"e", "f"} for i in selected):
                        raise InvalidRecord("Error or formula in a selected cell")
                    values = [c.value for c in cells]
                    values.extend([None] * (len(indexes) - len(values)))
                    row = TextRow(values, indexes, report)
                    item = AnmdmrMedication(
                        number, row.required("Cod CIM"), row.required("Denumire comerciala"),
                        row.required("DCI"), row.required("Forma farmaceutica"),
                        row.optional("Concentratie"), row.optional("Cod ATC"),
                        row.optional("Data actualizare"), row.optional("Ambalaj"),
                        row.optional("Nr / data ambalaj APP"),
                    )
                except InvalidRecord as exc:
                    report.rejections.append(f"Excel row {number}: {exc}")
                    continue
                records.append(item)
                if item.source_update_date is not None:
                    dates.add(item.source_update_date)
    except (OSError, EOFError, BadZipFile, ZlibError, InvalidFileException,
            ParseError, XMLSyntaxError, ExtractionError) as exc:
        raise ExtractionError(f"ANMDMR {path.name}, after {report.read} rows: {exc}") from exc
    if not report.read:
        raise ExtractionError(f"ANMDMR {path.name}: no data rows")
    return Batch("ANMDMR", path.name, records, report, tuple(sorted(dates)), sheet.title)
