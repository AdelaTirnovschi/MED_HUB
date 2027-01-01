import unittest
from dataclasses import replace

from app.matching import compare_doses, OID, key, match_catalog, mass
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


matched = match_catalog


class Matching(unittest.TestCase):
    def test_variants(self):
        x = fixture()
        row = x.anmdmr.records[0]
        x.anmdmr.records.extend([replace(row, source_row=3), replace(row, source_row=4, package="p", authorization_package_ref="ref2")])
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
            (dict(dci="Alfa hydrate"), "unknown_name"), (dict(dci="Alfa++Beta"), "composition_unknown"),
            (dict(dci="Alfa+Alfa"), "composition_unknown"),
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
        self.assertIsNone(matched(x).products[0].formulation)
        f.branded[0] = replace(med, ingredients=(replace(med.ingredients[0], reference="w2"),))
        self.assertIn("missing_fest_reference", matched(x).report["fest_rejections"])
        f.branded[0] = replace(med, ingredients=(IngredientRef("RefVirkestoff", "0", "s"),))
        self.assertEqual(matched(x).report["dose_comparisons"], {"unknown": 1})
        f.substances.append(f.substances[0])
        self.assertFalse(matched(x).products)

    def test_identity_without_product(self):
        x = fixture()
        row = x.anmdmr.records[0]
        x.fest.records.branded.clear()
        x.anmdmr.records[0] = replace(row, concentration="5mg/ml", atc_code=None)
        p, = matched(x).products
        self.assertEqual(p.fest_ids, (("s",),))
        self.assertFalse(p.links)
        self.assertIsNone(p.concentrations)
        self.assertEqual(p.atc_status, "unknown")

    def test_conflicting_wrapper_and_ambiguous_delimiter(self):
        x = fixture()
        f = x.fest.records
        f.substances.append(replace(f.substances[0], id="other"))
        self.assertFalse(matched(x).products)
        self.assertIn("w", matched(x).report["conflicts"])
        x = fixture()
        x.ema.records.append(replace(x.ema.records[0], source_record=4, name="Alfa+Beta", sms_id="c"))
        x.anmdmr.records[0] = replace(x.anmdmr.records[0], dci="Alfa+Beta")
        self.assertEqual(matched(x).report["rejected"], {"ambiguous_composition": [2]})

    def test_atc_and_cim(self):
        x = fixture()
        row = x.anmdmr.records[0]
        x.anmdmr.records[0] = replace(row, atc_code="A01AA02")
        self.assertEqual(matched(x).products[0].atc_status, "different")
        x.anmdmr.records.append(replace(row, source_row=3))
        self.assertEqual(matched(x).report["rejected"], {"cim_conflict": [2, 3]})

    def test_variant_collision(self):
        x = fixture()
        row = x.anmdmr.records[0]
        x.anmdmr.records.append(replace(row, source_row=3, package="other"))
        self.assertEqual(matched(x).report["rejected"], {"variant_conflict": [2, 3]})
        x.anmdmr.records[1] = replace(row, source_row=3, package=None, authorization_package_ref=None)
        self.assertEqual(len(matched(x).products), 2)

    def test_reversed_combination(self):
        x = fixture()
        f = x.fest.records
        sub = f.substances[0]
        f.substances.append(replace(sub, id="b", wrapper=replace(sub.wrapper, id="wb"),
                                    name="Beta", english_name="Beta"))
        strength = f.strengths[0]
        f.strengths.append(replace(strength, id="qb", wrapper=replace(strength.wrapper, id="wqb"),
                                   substance_ref="b", strength=Quantity("20", "mg")))
        med = f.branded[0]
        f.branded[0] = replace(med, ingredients=(IngredientRef("RefVirkestoffMedStyrke", "0", "qb"),
                                                replace(med.ingredients[0], sort_order="1")))
        row = x.anmdmr.records[0]
        x.anmdmr.records[0] = replace(row, dci="COMBINATII (Alfa+Beta)", concentration="10mg/20mg")
        p, = matched(x).products
        self.assertEqual(p.fest_ids, (("s",), ("b",)))
        self.assertEqual([i.name.sms_id for i in p.links[0].ingredients], ["b", "a"])
        for value in ("10mg/20mg", "20mg/10mg", "10mg+20mg", "10mg/ml+20mg/ml"):
            with self.subTest(value=value):
                x.anmdmr.records[0] = replace(row, dci="Alfa+Beta", concentration=value)
                p, = matched(x).products
                self.assertEqual(p.source.concentration, value)
                self.assertIsNone(p.concentrations)
                self.assertEqual(compare_doses(p, p.links[0]), "unknown")
        self.assertEqual(compare_doses(replace(p, concentrations=("10mg", "20mg")), p.links[0]), "unknown")
        x.anmdmr.records[0] = row
        self.assertFalse(matched(x).products[0].links)

    def test_single_ingredient_dose(self):
        x = fixture()
        p, = matched(x).products
        self.assertEqual(compare_doses(p, p.links[0]), "equal")
        x.anmdmr.records[0] = replace(p.source, concentration="20mg")
        p, = matched(x).products
        self.assertEqual(compare_doses(p, p.links[0]), "different")
