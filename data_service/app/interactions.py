from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from .matching import Catalog, OID
from .models.fest import FestCatalog, FestInteraction, FestNotEvaluated, InteractionMember

LEVELS = (1, 3, 4, 5, 7)
ATC = re.compile(r"[ABCDGHJLMNPRSV](?:[0-9]{2}(?:[A-Z](?:[A-Z](?:[0-9]{2})?)?)?)?")


@dataclass(frozen=True)
class Hit:
    product: int
    ingredient: int
    sms: str


@dataclass(frozen=True)
class Selection:
    rule: FestInteraction
    groups: tuple[tuple[tuple[Hit, ...], ...], ...]
    status: str
    unresolved: tuple[tuple[int, int], ...]


@dataclass
class Knowledge:
    rules: list[Selection]
    not_evaluated: list[FestNotEvaluated]
    report: dict

    def lookup(self, first: str, second: str) -> list[Selection]:
        if first == second:
            return []
        return [s for s in self.rules if any(
            a.sms == first and b.sms == second or a.sms == second and b.sms == first
            for left in s.groups[0] for right in s.groups[1] for a in left for b in right)]


def resolve(member: InteractionMember, catalog: Catalog, atc, sms):
    if member.atc and not member.substance_ref:
        code = member.atc
        if code.system == OID + "7180" and ATC.fullmatch(code.value):
            return tuple(atc.get(code.value, ()))
    if member.substance_ref and not member.atc:
        name = catalog.identities.get(member.substance_ref)
        if name:
            return tuple(sms.get(name.sms_id, ()))
    return None


def process(catalog: Catalog, fest: FestCatalog) -> Knowledge:
    atc = defaultdict(list)
    sms = defaultdict(list)
    for p, product in enumerate(catalog.products):
        for i, name in enumerate(product.names):
            hit = Hit(p, i, name.sms_id)
            sms[name.sms_id].append(hit)
            for length in LEVELS:
                atc[product.source.atc_code[:length]].append(hit)
    rules = []
    issues = {}
    counts = Counter()
    codes = Counter()
    missing = Counter()
    ids = Counter(r.id for r in fest.interactions)
    wrappers = Counter(r.wrapper.id for r in (*fest.interactions, *fest.not_evaluated))
    for rule in fest.interactions:
        codes[rule.relevance.value] += 1
        for field in ("mechanism", "handling", "situation"):
            if getattr(rule, field) is None:
                missing[field] += 1
        counts["incomplete_references"] += sum(not r.link for r in rule.references)
        counts["missing_bibliography"] += not rule.references
        if (ids[rule.id] != 1 or wrappers[rule.wrapper.id] != 1 or rule.wrapper.status.value != "A"
                or len(rule.groups) != 2 or any(not g.members for g in rule.groups)):
            issues[rule.id] = "invalid_rule"
            counts["unresolved"] += 1
            continue
        groups = []
        unresolved = []
        for g, group in enumerate(rule.groups):
            members = []
            for m, member in enumerate(group.members):
                hits = resolve(member, catalog, atc, sms)
                if hits is None:
                    unresolved.append((g, m))
                    counts["unresolved_members"] += 1
                else:
                    counts["valid_members"] += 1
                members.append(hits or ())
            groups.append(tuple(members))
            counts["valid_groups"] += not any(pos[0] == g for pos in unresolved)
        if unresolved:
            issues[rule.id] = unresolved
        left, right = ({h.sms for member in group for h in member} for group in groups)
        if left and right and len(left | right) > 1:
            status = "documented"
            if rule.relevance.value == "3" and rule.relevance.display == "Ingen tiltak nødvendig":
                status = "no_measures"
            rules.append(Selection(rule, tuple(groups), status, tuple(unresolved)))
            counts["relevant"] += 1
        else:
            counts["unresolved" if unresolved else "irrelevant"] += 1
    report = dict(read=len(fest.interactions), counts=dict(counts), codes=dict(codes),
                  missing=dict(missing), issues=issues, not_evaluated=len(fest.not_evaluated),
                  selected=[s.rule.id for s in rules])
    return Knowledge(rules, fest.not_evaluated, report)
