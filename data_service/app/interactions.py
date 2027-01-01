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
    ingredient: int | None = None


@dataclass(frozen=True)
class Selection:
    rule: FestInteraction
    groups: tuple[tuple[tuple[Hit, ...], ...], ...]
    status: str
    unresolved: tuple[tuple[int, int], ...]
    context: str = "unknown"


@dataclass
class Knowledge:
    rules: list[Selection]
    not_evaluated: list[FestNotEvaluated]
    report: dict

    def lookup(self, first: int, second: int) -> list[Selection]:
        if not isinstance(first, int) or not isinstance(second, int):
            raise TypeError("product_indices_required")
        if first == second:
            return []
        return [s for s in self.rules if any(
            contains(s.groups[0], a) and contains(s.groups[1], b)
            for a, b in ((first, second), (second, first)))]


def contains(group, product):
    return any(hit.product == product for members in group for hit in members)


def resolve(member: InteractionMember, catalog: Catalog, atc, direct):
    if member.atc and not member.substance_ref:
        code = member.atc
        if code.system == OID + "7180" and ATC.fullmatch(code.value):
            return atc.get(code.value, ())
    if member.substance_ref and not member.atc:
        if member.substance_ref in catalog.identities:
            return direct.get(member.substance_ref, ())
    return None


def process(catalog: Catalog, fest: FestCatalog) -> Knowledge:
    atc = defaultdict(list)
    direct = defaultdict(list)
    for p, product in enumerate(catalog.products):
        if product.atc_status == "confirmed":
            hit = Hit(p)
            for length in LEVELS:
                atc[product.source.atc_code[:length]].append(hit)
        for i, ids in enumerate(product.fest_ids):
            for sid in ids:
                direct[sid].append(Hit(p, i))
    atc = {code: tuple(hits) for code, hits in atc.items()}
    direct = {sid: tuple(hits) for sid, hits in direct.items()}
    scope = {}
    for hits in (*atc.values(), *direct.values()):
        products = {h.product for h in hits}
        substances = set()
        for h in hits:
            names = catalog.products[h.product].names
            if h.ingredient is not None:
                substances.add(names[h.ingredient].sms_id)
            else:
                substances.update(n.sms_id for n in names)
        scope[id(hits)] = (products, substances)
    rules = []
    issues = {}
    unsupported = {}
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
                hits = resolve(member, catalog, atc, direct)
                if hits is None:
                    unresolved.append((g, m))
                    counts["unresolved_members"] += 1
                    if member.atc:
                        unsupported.setdefault(rule.id, []).append((g, m, member.atc.value))
                        counts["unsupported_atc"] += 1
                    else:
                        counts["unresolved_direct"] += 1
                else:
                    counts["valid_members"] += 1
                    counts["members_with_hits" if hits else "members_without_hits"] += 1
                members.append(hits or ())
            groups.append(tuple(members))
            counts["valid_groups"] += not any(pos[0] == g for pos in unresolved)
        if unresolved:
            issues[rule.id] = unresolved
        left, right = (set().union(*(scope[id(h)][0] for h in group if h)) for group in groups)
        if left & right:
            counts["same_product_overlap"] += 1
        substances = set().union(*(scope[id(h)][1] for group in groups for h in group if h))
        if left and right and len(left | right) > 1 and len(substances) > 1:
            counts["context_unknown"] += 1
            counts["situational"] += rule.situation is not None
            status = "documented"
            if rule.relevance.value == "3" and rule.relevance.display == "Ingen tiltak nødvendig":
                status = "no_measures"
            rules.append(Selection(rule, tuple(groups), status, tuple(unresolved)))
            counts["relevant"] += 1
        else:
            counts["unresolved" if unresolved else "irrelevant"] += 1
    report = dict(read=len(fest.interactions), counts=dict(counts), codes=dict(codes),
                  missing=dict(missing), issues=issues, unsupported=unsupported, not_evaluated=len(fest.not_evaluated),
                  selected=[s.rule.id for s in rules])
    report["unique_selectors"] = len({id(h) for rule in rules for group in rule.groups for h in group if h})
    return Knowledge(rules, fest.not_evaluated, report)
