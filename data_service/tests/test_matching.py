import unittest
from dataclasses import replace

from app.matching import Formulation, OID, key, match_catalog, mass
from app.models.extraction import Batch, Diagnostics
from app.models.fest import (CodedValue, FestCatalog, FestMedication, FestSubstance,
                             FestSubstanceStrength, IngredientRef, Quantity, Wrapper)
from app.models.tabular import AnmdmrMedication, EmaSubstanceName
from app.pipeline.orchestrator import ExtractionResult


def fixture():
    w = Wrapper("w", "t", CodedValue("A", None, None))
    code = CodedValue("A01AA01", None, OID + "7180")
    row = AnmdmrMedication(2, "c", "brand", "Alfa", "F", "0,01g", code.value, None, "pack", "ref")
    name = EmaSubstanceName(1, "a", "ALFA", False, "Latin", "Human use", "Current",
                            None, None, None, None, None, None)
    names = [name, replace(name, source_record=2, name="Alpha", language="English", preferred=True),
             replace(name, source_record=3, name="Beta", sms_id="b", language="English")]
    sub = FestSubstance(w, "s", "Alpha", "Alpha", ())
    strength = FestSubstanceStrength(replace(w, id="w2"), "q", "s", Quantity("10", "mg"),
                                     CodedValue("L", "Lik", OID + "7445"), None, None, None, None, None)
    med = FestMedication(replace(w, id="w3"), "m", "brand", "M", "M", code,
                         CodedValue("53", None, OID + "7448"), "Tablet",
                         (CodedValue("53", None, OID + "7477"),),
                         (IngredientRef("RefVirkestoffMedStyrke", "0", "q"),), (), ())
    fest = FestCatalog([med], [], [sub], [strength])
    return ExtractionResult(*(Batch(k, k, v, Diagnostics()) for k, v in
                              (("a", [row]), ("e", names), ("f", fest))))


def matched(result):
    return match_catalog(result, lambda row: Formulation("F", "Tablet", "53", "53", "fixture"))


class Matching(unittest.TestCase):
    def test_variants(self):
        x = fixture()
        row = x.anmdmr.records[0]
        x.anmdmr.records.extend([replace(row, source_row=3), replace(row, source_row=4, package="p")])
        c = matched(x)
        self.assertEqual([p.rows for p in c.products], [(2, 3), (4,)])
        self.assertEqual(c, matched(x))
        self.assertEqual(c.products[0].names[0].source_record, 1)
        self.assertEqual(key(" A\u0301  b "), "á b")
        self.assertEqual(mass("10000µg"), 10)
        self.assertRaises(ValueError, mass, "10mg/ml")

    def test_rejections(self):
        for changes, reason in [
            (dict(dci="Alfa salt"), "unknown_name"), (dict(dci="Alfa+Beta"), "composition_unknown"),
            (dict(dci="Beta"), "composition_unknown"), (dict(concentration="5mg"), "concentration_conflict"),
            (dict(atc_code="A01AA02"), "atc_conflict"), (dict(pharmaceutical_form="G"), "form_unknown")
        ]:
            x = fixture()
            x.anmdmr.records[0] = replace(x.anmdmr.records[0], **changes)
            self.assertEqual(matched(x).report["rejected"], {reason: [2]})
        x = fixture()
        x.ema.records.append(replace(x.ema.records[0], sms_id="c"))
        self.assertEqual(matched(x).report["rejected"], {"ambiguous_ema": [2]})

    def test_references(self):
        x = fixture()
        f = x.fest.records
        med = f.branded[0]
        f.branded[0] = replace(med, routes=(replace(med.routes[0], value="8"),))
        self.assertEqual(matched(x).report["rejected"], {"route_conflict": [2]})
        f.branded[0] = replace(med, ingredients=(replace(med.ingredients[0], reference="w2"),))
        self.assertIn("missing_fest_reference", matched(x).report["fest_rejections"])
        f.branded[0] = replace(med, ingredients=(IngredientRef("RefVirkestoff", "0", "s"),))
        self.assertEqual(matched(x).report["rejected"], {"concentration_unknown": [2]})
        f.substances.append(f.substances[0])
        self.assertFalse(matched(x).products)
