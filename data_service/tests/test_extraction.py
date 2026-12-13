import csv
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import Workbook

from app.config import source_paths
from app.extraction.anmdmr import extract_anmdmr
from app.extraction.ema import extract_ema
from app.extraction.fest import extract_fest
from app.main import main
from app.models.extraction import ExtractionError
from app.pipeline.orchestrator import run_extraction

EXCEL_HEADER = ["DCI", "Cod CIM", "Denumire comerciala", "Forma farmaceutica",
                "Data actualizare", "Cod ATC", "Concentratie"]
CSV_HEADER = ["#SMS_ID", "Substance_Name", "Is_Preferred_Name", "Language",
              "Substance_Domain", "Status"]
NAME = 'Name, "alias"\nline two'


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.config = source_paths(self.directory)
        self.xml = Path(__file__).with_name("mini_fest.xml").read_text(encoding="utf-8")

    def excel(self, header=EXCEL_HEADER, invalid=False, ambiguous=False):
        book = Workbook()
        sheet = book.active
        sheet.append(header)
        for _ in range(2):
            sheet.append(["NA", "001", " A ", "F", "01.01.26"])
        if invalid:
            sheet.append(["NA", None, "A", "F", "01.01.26"])
        if ambiguous:
            book.copy_worksheet(sheet)
        book.save(self.config.anmdmr)
        book.close()

    def csv(self, header=CSV_HEADER, extra=()):
        with self.config.ema.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerow(["002", NAME, "False", "Latin", "Veterinary use", "Current"])
            writer.writerow(["002", "NA", "True", "English", "Human use", "Current"])
            writer.writerows(extra)

    def archive(self, xml):
        with ZipFile(self.config.fest, "w") as archive:
            archive.writestr("fest251.xml", xml.encode("utf-8"))

    def test_excel_rows(self):
        self.excel(invalid=True)
        batch = extract_anmdmr(self.config.anmdmr)
        self.assertEqual([(r.source_row, r.cim, r.dci, r.trade_name) for r in batch.records],
                         [(2, "001", "NA", " A "), (3, "001", "NA", " A ")])
        self.assertEqual(batch.diagnostics.missing["Cod ATC"], 2)
        self.assertIsNone(batch.records[0].concentration)
        self.assertIn("Excel row 4: Missing Cod CIM", batch.diagnostics.rejections)
        self.assertEqual(batch.diagnostics.read, 3)

    def test_excel_header_and_sheet(self):
        self.config.anmdmr.write_bytes(b"bad")
        with self.assertRaisesRegex(ExtractionError, "ANMDMR"):
            extract_anmdmr(self.config.anmdmr)
        self.excel(header=EXCEL_HEADER[:-1])
        with self.assertRaisesRegex(ExtractionError, "Concentratie"):
            extract_anmdmr(self.config.anmdmr)
        self.excel(ambiguous=True)
        with self.assertRaisesRegex(ExtractionError, "compatible sheet"):
            extract_anmdmr(self.config.anmdmr)

    def test_csv_rows(self):
        self.csv(extra=[["003"], ["003", "X", "no", "Latin", "Human use", "Current"]])
        batch = extract_ema(self.config.ema)
        self.assertEqual([(r.source_record, r.sms_id, r.name, r.preferred) for r in batch.records],
                         [(1, "002", NAME, False), (2, "002", "NA", True)])
        self.assertEqual(batch.diagnostics.accepted, 2)
        self.assertIn("CSV record 3", batch.diagnostics.rejections[0])
        self.assertIn("CSV record 4", batch.diagnostics.rejections[1])

    def test_csv_header_and_quoting(self):
        for header in (CSV_HEADER[1:], CSV_HEADER + ["Language"]):
            self.csv(header=header)
            with self.assertRaisesRegex(ExtractionError, "header"):
                extract_ema(self.config.ema)
        self.csv()
        with self.config.ema.open("a", encoding="utf-8") as stream:
            stream.write('3,"open')
        with self.assertRaisesRegex(ExtractionError, "after 2 records"):
            extract_ema(self.config.ema)

    def test_full_bundle(self):
        self.excel()
        self.csv()
        self.archive(self.xml)
        result = run_extraction(self.config)
        self.assertTrue(result.complete)
        self.assertEqual([len(result.anmdmr.records), len(result.ema.records)], [2, 2])
        catalog = result.fest.records
        product, = catalog.branded
        self.assertEqual((product.wrapper.id, product.id), ("w1", "p1"))
        self.assertEqual([r.display for r in product.routes], ["Æ", "Ø"])
        self.assertEqual([(i.kind, i.reference, i.sort_order) for i in product.ingredients],
                         [("RefVirkestoff", "s", "02"), ("RefVirkestoffMedStyrke", "q", "01")])
        self.assertEqual(catalog.generic[0].package_refs, ("pack",))
        self.assertEqual(catalog.generic[0].branded_refs, ("p1",))
        self.assertEqual(catalog.substances[0].substance_refs, ("s2", "s3"))
        strength, = catalog.strengths
        self.assertEqual((strength.strength.value, strength.denominator.unit,
                          strength.upper_value, strength.alternative.value,
                          strength.alternative_denominator.unit), ("1.00", "ml", "2", "3", "l"))
        rule, = catalog.interactions
        self.assertEqual(rule.wrapper.status.value, "B")
        self.assertEqual(rule.consequence, " Økt følsomhet. ")
        self.assertEqual(rule.relevance.display, "Bør unngås")
        self.assertIsNone(rule.mechanism)
        self.assertEqual([r.value for r in rule.display_rules], ["1", "2"])
        self.assertEqual([(r.source, r.link) for r in rule.references], [("Kilde æ", "ref"), ("To", None)])
        first, second = rule.groups
        self.assertEqual(first.members[0].atc.system, "sys")
        self.assertEqual(first.members[1].substance_ref, "s")
        self.assertIsNone(second.name)
        entry, = catalog.not_evaluated
        self.assertEqual((entry.id, entry.wrapper.id, entry.atc.value), (None, "w6", "X"))
        self.assertEqual(result.fest.diagnostics.read, 6)

    def test_fest_structure(self):
        self.config.fest.write_bytes(b"bad")
        with self.assertRaises(ExtractionError):
            extract_fest(self.config.fest)
        for xml in (self.xml[:-9], "<!DOCTYPE FEST>" + self.xml,
                    self.xml.replace("InteraksjonIkkeVurdert", "Unknown"),
                    self.xml.replace("f:VirkestoffMedStyrke", "VirkestoffMedStyrke")):
            self.archive(xml)
            with self.assertRaises(ExtractionError):
                extract_fest(self.config.fest)
        self.archive(self.xml)
        with self.assertRaisesRegex(ExtractionError, "XML size"):
            extract_fest(self.config.fest, max_xml_bytes=32)

    def test_ambiguous_interaction_is_rejected(self):
        for xml in (self.xml.replace('<Atc V="Y"/>', '<Atc V="Y"/><RefVirkestoff>s</RefVirkestoff>'),
                    self.xml.replace("</Interaksjon>", "<Substansgruppe/></Interaksjon>")):
            self.archive(xml)
            batch = extract_fest(self.config.fest)
            self.assertEqual(batch.records.interactions, [])
            self.assertEqual(batch.diagnostics.accepted, 5)
            self.assertIn("Id=w5", batch.diagnostics.rejections[0])

    def test_generic_without_atc_and_unknown_payload(self):
        xml = self.xml.replace('<f:Atc V="G"/>', '')
        extra = "<OppfInteraksjon><Id>extra</Id><Unexpected/></OppfInteraksjon>"
        self.archive(xml.replace("</KatInteraksjon>", extra + "</KatInteraksjon>"))
        batch = extract_fest(self.config.fest)
        self.assertEqual((batch.diagnostics.read, batch.diagnostics.accepted), (7, 5))
        self.assertIn("Atc", batch.diagnostics.rejections[0])
        self.assertIn("Unexpected payload", batch.diagnostics.rejections[1])

    def test_empty_optional_xml_values(self):
        xml = self.xml.replace('<Lenke V="ref"/>', '<Lenke/>')
        self.archive(xml.replace("<Handtering>Håndtering</Handtering>", "<Handtering> </Handtering>"))
        batch = extract_fest(self.config.fest)
        rule, = batch.records.interactions
        self.assertIsNone(rule.handling)
        self.assertIsNone(rule.references[0].link)
        self.assertEqual(batch.diagnostics.missing["Handtering"], 1)

    def test_archive_member_must_be_unique(self):
        with ZipFile(self.config.fest, "w") as archive:
            archive.writestr("other.xml", self.xml)
        with self.assertRaisesRegex(ExtractionError, "found 0"):
            extract_fest(self.config.fest)
        with ZipFile(self.config.fest, "w") as archive:
            archive.writestr("fest251.xml", self.xml)
            with self.assertWarns(UserWarning):
                archive.writestr("fest251.xml", self.xml)
        with self.assertRaisesRegex(ExtractionError, "found 2"):
            extract_fest(self.config.fest)

    def test_cli_partial_and_fatal(self):
        self.excel(invalid=True)
        self.csv()
        self.archive(self.xml)
        args = ["--datasets-dir", str(self.directory)]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(args), 1)
        self.assertIn("Extraction incomplete", out.getvalue())
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(args + ["--ema", str(self.directory / "absent.csv")]), 2)
        self.assertIn("EMA SMS absent.csv", err.getvalue())

    def test_selected_fest_fields_require_their_namespace(self):
        cases = (
            ("Substansgruppe/Substans", "w5"), ("Substansgruppe", "w5"),
            ("Referanse", "w5"), ("Referanse/Lenke", "w5"), ("Visningsregel", "w5"),
            ("SortertVirkestoffMedStyrke", "w1"), ("SortertVirkestoffUtenStyrke", "w1"),
            ("AdministreringLegemiddel", "w1"),
            ("AdministreringLegemiddel/Administrasjonsvei", "w1"),
            ("RefLegemiddelMerkevare", "w2"), ("RefPakning", "w2"),
            ("Virkestoff/RefVirkestoff", "w3"),
        )
        for path, wrapper_id in cases:
            with self.subTest(path=path):
                root = ET.fromstring(self.xml)
                child = root.find(".//" + "/".join("{*}" + part for part in path.split("/")))
                name = path.split("/")[-1]
                child.tag = "{urn:unexpected}" + name
                self.archive(ET.tostring(root, encoding="unicode"))
                batch = extract_fest(self.config.fest)
                self.assertEqual((batch.diagnostics.read, batch.diagnostics.accepted), (6, 5))
                issue, = batch.diagnostics.rejections
                self.assertIn("Id=" + wrapper_id, issue)
                self.assertIn("namespace", issue)
                self.assertIn(name, issue)

    def test_unselected_fest_extension_is_ignored(self):
        root = ET.fromstring(self.xml)
        group = root.find(".//{*}Substansgruppe")
        extra = ET.SubElement(group, "{urn:extension}Annotation")
        ET.SubElement(extra, "{urn:extension}Substans")
        self.archive(ET.tostring(root, encoding="unicode"))
        batch = extract_fest(self.config.fest)
        self.assertEqual(batch.diagnostics.accepted, 6)
        self.assertEqual(len(batch.records.interactions[0].groups[0].members), 2)

    def test_duplicate_selected_sections_are_fatal(self):
        for name in ("KatInteraksjon", "KatLegemiddelMerkevare",
                     "KatLegemiddelVirkestoff", "KatVirkestoff"):
            with self.subTest(section=name):
                root = ET.fromstring(self.xml)
                root.append(root.find("{*}" + name))
                self.archive(ET.tostring(root, encoding="unicode"))
                with self.assertRaisesRegex(ExtractionError, "Duplicate.*" + name):
                    extract_fest(self.config.fest)

    def test_source_paths_use_canonical_names_or_explicit_overrides(self):
        first = self.directory / "sms-substances-list-20260101.csv"
        second = self.directory / "sms-substances-list-20260102.csv"
        first.touch()
        second.touch()
        config = source_paths(self.directory)
        self.assertEqual(config.ema, self.directory / "sms-substances-list.csv")
        self.assertEqual(config.anmdmr.name, "nomenclator.xlsx")
        self.assertEqual(config.fest.name, "fest251.zip")
        self.assertEqual(source_paths(self.directory, ema=second).ema, second)

    def test_excel_decoder_errors_and_programming_errors_are_distinct(self):
        with ZipFile(self.config.anmdmr, "w") as archive:
            archive.writestr("unrelated.xml", "<test/>")
        with self.assertRaisesRegex(ExtractionError, "ANMDMR"):
            extract_anmdmr(self.config.anmdmr)
        self.excel()
        with patch("app.extraction.anmdmr.AnmdmrMedication", side_effect=TypeError("model bug")):
            with self.assertRaisesRegex(TypeError, "model bug"):
                extract_anmdmr(self.config.anmdmr)
