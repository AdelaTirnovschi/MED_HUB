from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
import re
from unicodedata import normalize

from .models.fest import FestMedication, FestSubstance, FestSubstanceStrength
from .models.tabular import AnmdmrMedication, EmaSubstanceName
from .pipeline.orchestrator import ExtractionResult

OID = "2.16.578.1.12.4.1.1."
ATC = re.compile(r"[ABCDGHJLMNPRSV][0-9]{2}[A-Z]{2}[0-9]{2}")


def key(value: str) -> str:
    return " ".join(normalize("NFC", value).lower().split())


class Names:
    def __init__(self, names: list[EmaSubstanceName]):
        self.by_id = defaultdict(list)
        self.by_name = defaultdict(dict)
        for item in names:
            self.by_id[item.sms_id].append(item)
            if item.domain == "Human use" and item.status == "Current":
                self.by_name[key(item.name)].setdefault(item.sms_id, []).append(item)

    def resolve(self, name: str, languages: set[str]) -> EmaSubstanceName:
        candidates = self.by_name.get(key(name), {})
        if len(candidates) > 1:
            raise ValueError("ambiguous_ema")
        if candidates:
            records = [r for r in next(iter(candidates.values())) if r.language in languages]
            if records:
                return min(records, key=lambda r: (not r.preferred, r.source_record))
        raise ValueError("unknown_name")


@dataclass(frozen=True)
class Formulation:
    form: str
    long_form: str
    short_code: str
    route: str
    evidence: str


@dataclass(frozen=True)
class Ingredient:
    substance: FestSubstance
    name: EmaSubstanceName
    strength: FestSubstanceStrength | None


@dataclass(frozen=True)
class Link:
    product: FestMedication
    ingredients: tuple[Ingredient, ...]


@dataclass(frozen=True)
class Product:
    source: AnmdmrMedication
    rows: tuple[int, ...]
    names: tuple[EmaSubstanceName, ...]
    links: tuple[Link, ...]
    formulation: Formulation


@dataclass
class Catalog:
    products: list[Product]
    substances: dict[str, FestSubstance]
    identities: dict[str, EmaSubstanceName]
    report: dict
    versions: dict


def mass(value: str | None) -> Decimal:
    match = re.fullmatch(r"([0-9]+(?:[.,][0-9]+)?)\s*(mg|g|µg|μg)", (value or "").strip())
    if not match:
        raise ValueError("concentration_unknown")
    number, unit = match.groups()
    amount = Decimal(number.replace(",", "."))
    if amount <= 0 or len(number) > 18:
        raise ValueError("concentration_unknown")
    return amount * {"mg": 1, "g": 1000, "µg": Decimal("0.001"), "μg": Decimal("0.001")}[unit]


def dose(item: FestSubstanceStrength | None) -> Decimal:
    if (not item or item.operator.value != "L" or item.operator.system != OID + "7445"
            or item.denominator or item.upper_value or item.alternative
            or item.alternative_denominator or item.combination_atc):
        raise ValueError("concentration_unknown")
    return mass(item.strength.value + " " + (item.strength.unit or ""))


def components(dci: str) -> list[str]:
    value = key(dci)
    if value.startswith("combinatii"):
        match = re.fullmatch(r"combinatii \(([^()]+)\)", value)
        if not match or "+" not in match[1]:
            raise ValueError("composition_unknown")
        value = match[1]
    parts = value.split("+")
    if len(parts) > 1 and any(not re.fullmatch(r"[\w -]+", p) or not p.strip() for p in parts):
        raise ValueError("composition_unknown")
    return parts


def unique(items):
    counts = Counter(i.id for i in items)
    return {i.id: i for i in items if counts[i.id] == 1 and i.wrapper.status.value == "A"}


def resolve_link(product, strengths, substances, identities):
    ingredients = []
    for ref in product.ingredients:
        strength = None
        target = ref.reference
        if ref.kind == "RefVirkestoffMedStyrke":
            strength = strengths.get(target)
            if not strength:
                raise ValueError("missing_fest_reference")
            target = strength.substance_ref
        elif ref.kind != "RefVirkestoff":
            raise ValueError("missing_fest_reference")
        if target not in substances:
            raise ValueError("missing_fest_reference")
        if target not in identities:
            raise ValueError("composition_unknown")
        ingredients.append(Ingredient(substances[target], identities[target], strength))
    if not ingredients or len({i.name.sms_id for i in ingredients}) != len(ingredients):
        raise ValueError("composition_unknown")
    return Link(product, tuple(ingredients))


def compare(row, names, link, formulation):
    product = link.product
    if tuple(i.name.sms_id for i in link.ingredients) != tuple(n.sms_id for n in names):
        return "composition_unknown"
    if not formulation or key(row.pharmaceutical_form) != key(formulation.form):
        return "form_unknown"
    if (not product.short_form or product.short_form.system != OID + "7448"
            or product.short_form.value != formulation.short_code
            or key(product.long_form or "") != key(formulation.long_form)):
        return "form_conflict"
    if not product.routes:
        return "route_unknown"
    if len(product.routes) != 1 or (product.routes[0].system, product.routes[0].value) != (
            OID + "7477", formulation.route):
        return "route_conflict"
    amounts = (row.concentration or "").split("+")
    if len(amounts) != len(names):
        return "concentration_unknown"
    try:
        if [mass(v) for v in amounts] != [dose(i.strength) for i in link.ingredients]:
            return "concentration_conflict"
    except ValueError as exc:
        return str(exc)
    return None


def documented(row: AnmdmrMedication) -> Formulation | None:
    for brand, dci, atc, amounts in (
        ("eliquis", "apixabanum", "B01AF02", ("2,5", "5")),
        ("xarelto", "rivaroxabanum", "B01AF01", ("2,5", "10", "15", "20")),
        ("jardiance", "empagliflozinum", "A10BK03", ("10", "25")),
        ("norvir", "ritonavirum", "J05AE03", ("100",)),
        ("brilique", "ticagrelor", "B01AC24", ("60", "90")),
    ):
        for amount in amounts:
            labels = (brand,) if brand == "brilique" else (f"{brand} {amount} mg", f"{brand} {amount}mg")
            if (key(row.trade_name) in labels
                    and key(row.dci) == dci
                    and row.atc_code == atc and key(row.concentration or "") in
                    (amount + "mg", amount + " mg")):
                return Formulation("COMPR. FILM.", "Tablett, filmdrasjert", "53", "53",
                                   f"EMA EPAR {brand} 2027-01-01 §§2,3,4.2")
    return None


def match_catalog(result: ExtractionResult, evidence=documented) -> Catalog:
    index = Names(result.ema.records)
    fest = result.fest.records
    meds = fest.branded + fest.generic
    substances = unique(fest.substances)
    strengths = unique(fest.strengths)
    identities = {}
    failures = defaultdict(list)
    for sid, sub in substances.items():
        try:
            name = index.resolve(sub.english_name or "", {"English"})
            local = index.by_name.get(key(sub.name), {})
            if local and set(local) != {name.sms_id}:
                raise ValueError("ambiguous_ema")
            identities[sid] = name
        except ValueError as exc:
            failures[str(exc)].append(sid)
    by_atc = defaultdict(list)
    links = defaultdict(list)
    for item in unique(meds).values():
        try:
            if not item.atc or item.atc.system != OID + "7180" or not ATC.fullmatch(item.atc.value):
                raise ValueError("atc_unknown")
            link = resolve_link(item, strengths, substances, identities)
            by_atc[item.atc.value].append(link)
            links[tuple(i.name.sms_id for i in link.ingredients)].append(item.atc.value)
        except ValueError as exc:
            failures[str(exc)].append(item.id)
    conflicts = []
    for group in (fest.substances, fest.strengths, meds):
        conflicts.extend(k for k, n in Counter(i.id for i in group).items() if n > 1)
    wrappers = Counter(i.wrapper.id for i in (*meds, *fest.substances, *fest.strengths))
    conflicts.extend(k for k, n in wrappers.items() if n > 1)
    groups = defaultdict(list)
    for row in result.anmdmr.records:
        groups[replace(row, source_row=0)].append(row)
    by_cim = defaultdict(set)
    for row in groups:
        by_cim[row.cim].add((row.dci, row.atc_code, row.concentration, row.pharmaceutical_form))
    products = []
    rejected = defaultdict(list)
    combinations = Counter()
    seen = set()
    for records in groups.values():
        row = records[0]
        rows = tuple(r.source_row for r in records)
        combined = "+" in row.dci or key(row.dci).startswith("combinatii")
        try:
            if len(by_cim[row.cim]) > 1:
                raise ValueError("cim_conflict")
            names = tuple(index.resolve(p, {"Latin", "Romanian", "English"}) for p in components(row.dci))
            ids = tuple(n.sms_id for n in names)
            seen.update(ids)
            if len(set(ids)) != len(ids):
                raise ValueError("composition_unknown")
            if not ATC.fullmatch(row.atc_code or ""):
                raise ValueError("atc_unknown")
            if row.atc_code not in links[ids]:
                raise ValueError("atc_conflict" if links[ids] else "composition_unknown")
            form = evidence(row)
            choices = []
            reasons = set()
            for link in by_atc[row.atc_code]:
                issue = compare(row, names, link, form)
                if issue:
                    reasons.add(issue)
                else:
                    choices.append(link)
            if not choices:
                raise ValueError(max(reasons, key=lambda x: (x.split("_")[0] in
                                 ("concentration", "route"), x.startswith("route"), x.startswith("form"), x)))
            products.append(Product(row, rows, names, tuple(choices), form))
            if combined:
                combinations["accepted"] += 1
        except ValueError as exc:
            rejected[str(exc)].extend(rows)
            if combined:
                combinations["rejected"] += 1
    total = len(result.anmdmr.records)
    accepted = sum(len(p.rows) for p in products)
    report = dict(rows=total, distinct=len(groups), duplicates=total - len(groups),
                  repeated_cim=total - len({r.cim for r in result.anmdmr.records}),
                  cim_conflicts=[cim for cim, values in sorted(by_cim.items()) if len(values) > 1],
                  resolved_sms=len(seen), eligible_sms=len({n.sms_id for p in products for n in p.names}),
                  combinations=dict(combinations), products=len(products), accepted_rows=accepted,
                  rejected_rows=total - accepted, coverage=f"{accepted}/{total}",
                  matches=sum(len(p.links) for p in products), conflicts=conflicts,
                  rejection_counts={k: len(v) for k, v in rejected.items()}, rejected=dict(rejected),
                  fest_rejections=dict(failures), examples=[(p.rows, p.source.cim,
                  [n.sms_id for n in p.names], [l.product.id for l in p.links]) for p in products[:5]])
    versions = {b.source: (b.filename, b.member, b.versions) for b in (result.anmdmr, result.ema, result.fest)}
    return Catalog(products, substances, identities, report, versions)
