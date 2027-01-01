import unittest
from dataclasses import replace

from app.interactions import process
from app.models.fest import FestInteraction, InteractionGroup, InteractionMember, Reference
from test_matching import fixture, matched


def knowledge():
    x = fixture()
    f = x.fest.records
    row = x.anmdmr.records[0]
    x.anmdmr.records.append(replace(row, source_row=3, dci="Alfa+Beta", concentration="10mg+10mg",
                                    cim="d", atc_code="A01AB01"))
    med = f.branded[0]
    sub = f.substances[0]
    strength = f.strengths[0]
    f.substances.append(replace(sub, id="b", wrapper=replace(sub.wrapper, id="wb"),
                                name="Beta", english_name="Beta"))
    f.strengths.append(replace(strength, id="qb", wrapper=replace(strength.wrapper, id="wqb"),
                               substance_ref="b"))
    f.branded.append(replace(med, id="mb", wrapper=replace(med.wrapper, id="wmb"),
                             atc=replace(med.atc, value="A01AB01"),
                             ingredients=med.ingredients + (replace(med.ingredients[0], reference="qb",
                                                                    sort_order="1"),)))
    exact = InteractionMember("a", med.atc, None)
    parent = replace(exact, atc=replace(med.atc, value="A01AB"))
    direct = InteractionMember("b", None, "b")
    group = InteractionGroup("g", (exact, replace(direct, substance_ref="missing")))
    rule = FestInteraction(replace(med.wrapper, id="wr"), "r", replace(med.atc, value="2"),
                           "text", None, med.atc, "text", "context", (med.atc,),
                           (Reference("source", None),), (group, InteractionGroup(None, (direct,))))
    f.interactions.extend([rule, replace(rule, id="q", wrapper=replace(rule.wrapper, id="wq"),
                                         groups=(group, InteractionGroup(None, (parent,))))])
    return matched(x), f


class Interactions(unittest.TestCase):
    def test_selectors(self):
        c, f = knowledge()
        k = process(c, f)
        self.assertEqual(len(k.lookup("b", "a")), 2)
        self.assertEqual(k.lookup("a", "a"), [])
        self.assertEqual(k.rules[0].unresolved, ((0, 1),))
        self.assertEqual(k.rules[0].rule, f.interactions[0])
        self.assertEqual(len(k.rules[1].groups[1][0]), 2)
        self.assertEqual(k.rules[0].groups[1][0][0].ingredient, 1)

    def test_invalid_and_same_group(self):
        c, f = knowledge()
        rule = f.interactions[0]
        group = rule.groups[0]
        member = group.members[0]
        for code in ("A01AA0", "A01AA01X", "A01AA01"):
            other = replace(member, atc=replace(member.atc, value=code))
            f.interactions[:] = [replace(rule, groups=(group, InteractionGroup(None, (other,))))]
            self.assertFalse(process(c, f).rules)
        f.interactions[:] = [replace(rule, relevance=replace(rule.relevance, value="3",
                                                             display="Ingen tiltak nødvendig"))]
        self.assertEqual(process(c, f).rules[0].status, "no_measures")
