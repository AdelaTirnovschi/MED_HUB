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
    fest_ids: tuple[tuple[str, ...], ...]
    atc_status: str
    fest_atcs: tuple[str, ...]
    concentrations: tuple[str, ...] | None

    formulation: str | None = None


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


def concentrations(row: AnmdmrMedication, count: int) -> tuple[str, ...] | None:
    value = row.concentration or ""
    parts = tuple(re.split(r"[+/]", value))
    if len(parts) != count:
        return None
    try:
        for part in parts:
            mass(part)
    except ValueError:
        return None
    return parts


def compare_doses(product: Product, link: Link) -> str:
    if product.concentrations is None:
        return "unknown"
    try:
        expected = {name.sms_id: mass(amount)
                    for name, amount in zip(product.names, product.concentrations, strict=True)}
        actual = {item.name.sms_id: dose(item.strength) for item in link.ingredients}
    except ValueError:
        return "unknown"
    return "equal" if expected == actual else "different"


def match_catalog(result: ExtractionResult) -> Catalog:
    index = Names(result.ema.records)
    fest = result.fest.records
    meds = fest.branded + fest.generic
    wrappers = Counter(i.wrapper.id for i in (*meds, *fest.substances, *fest.strengths))
    substances = {sid: s for sid, s in unique(fest.substances).items() if wrappers[s.wrapper.id] == 1}
    strengths = {sid: s for sid, s in unique(fest.strengths).items() if wrappers[s.wrapper.id] == 1}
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
    by_sms = defaultdict(list)
    for sid, name in sorted(identities.items()):
        by_sms[name.sms_id].append(sid)
    links = defaultdict(lambda: defaultdict(list))
    for item in unique(meds).values():
        try:
            if wrappers[item.wrapper.id] != 1:
                raise ValueError("conflicting_source_ids")
            if not item.atc or item.atc.system != OID + "7180" or not ATC.fullmatch(item.atc.value):
                raise ValueError("atc_unknown")
            link = resolve_link(item, strengths, substances, identities)
            ids = tuple(sorted(i.name.sms_id for i in link.ingredients))
            links[ids][item.atc.value].append(link)
        except ValueError as exc:
            failures[str(exc)].append(item.id)
    conflicts = []
    for group in (fest.substances, fest.strengths, meds):
        conflicts.extend(k for k, n in Counter(i.id for i in group).items() if n > 1)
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
    counts = Counter()
    statuses = Counter()
    doses = Counter()
    diagnostics = Counter()
    variants = Counter((r.cim, r.authorization_package_ref) for r in groups)
    for records in groups.values():
        row = records[0]
        rows = tuple(r.source_row for r in records)
        combined = "+" in row.dci or key(row.dci).startswith("combinatii")
        try:
            if len(by_cim[row.cim]) > 1:
                raise ValueError("cim_conflict")
            if variants[row.cim, row.authorization_package_ref] > 1:
                raise ValueError("variant_conflict")
            parts = components(row.dci)
            if len(parts) > 1:
                for start in range(len(parts)):
                    for end in range(start + 2, len(parts) + 1):
                        if key("+".join(parts[start:end])) in index.by_name:
                            raise ValueError("ambiguous_composition")
            names = tuple(index.resolve(p, {"Latin", "Romanian", "English"}) for p in parts)
            ids = tuple(n.sms_id for n in names)
            if len(set(ids)) != len(ids):
                raise ValueError("composition_unknown")
            seen.update(ids)
            counts["ema_complete"] += len(rows)
            fest_ids = tuple(tuple(by_sms[sms]) for sms in ids)
            if not all(fest_ids):
                counts["partial" if any(fest_ids) else "no_fest"] += len(rows)
                raise ValueError("composition_unknown")
            counts["fest_complete"] += len(rows)
            evidence = links.get(tuple(sorted(ids)), {})
            valid = ATC.fullmatch(row.atc_code or "")
            choices = tuple(evidence.get(row.atc_code, ())) if valid else ()
            status = "confirmed" if choices else "different" if valid and evidence else "unknown"
            statuses[status] += len(rows)
            amounts = concentrations(row, len(ids))
            product = Product(row, rows, names, choices, fest_ids, status, tuple(sorted(evidence)), amounts)
            products.append(product)
            counts["concentration_unknown"] += amounts is None
            counts["composition_evidence"] += bool(evidence)
            if choices:
                diagnostics["unordered"] += len(rows)
                diagnostics["unordered_combo"] += len(rows) * combined
                if any(tuple(i.name.sms_id for i in link.ingredients) == ids for link in choices):
                    diagnostics["ordered"] += len(rows)
                    diagnostics["ordered_combo"] += len(rows) * combined
                doses.update(compare_doses(product, link) for link in choices)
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
                  identities=dict(counts), atc_status=dict(statuses), dose_comparisons=dict(doses),
                  composition_diagnostic=dict(diagnostics), formulation_unknown=len(products),
                  fest_identities=len({sid for p in products for group in p.fest_ids for sid in group}),
                  identity_links=sum(len(group) for p in products for group in p.fest_ids),
                  combinations=dict(combinations), products=len(products), accepted_rows=accepted,
                  rejected_rows=total - accepted, coverage=f"{accepted}/{total}",
                  matches=sum(len(p.links) for p in products), conflicts=conflicts,
                  rejection_counts={k: len(v) for k, v in rejected.items()}, rejected=dict(rejected),
                  fest_rejections=dict(failures), examples=[(p.rows, p.source.cim,
                  [n.sms_id for n in p.names], [l.product.id for l in p.links]) for p in products[:5]])
    versions = {b.source: (b.filename, b.member, b.versions) for b in (result.anmdmr, result.ema, result.fest)}
    return Catalog(products, substances, identities, report, versions)
