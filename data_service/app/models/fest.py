from dataclasses import dataclass, field


@dataclass(slots=True, frozen=True)
class CodedValue:
    value: str
    display: str | None
    system: str | None


@dataclass(slots=True, frozen=True)
class Quantity:
    value: str
    unit: str | None


@dataclass(slots=True, frozen=True)
class Wrapper:
    id: str
    timestamp: str
    status: CodedValue


@dataclass(slots=True, frozen=True)
class FestSubstance:
    wrapper: Wrapper
    id: str
    name: str
    english_name: str | None
    substance_refs: tuple[str, ...]


@dataclass(slots=True, frozen=True)
class FestSubstanceStrength:
    wrapper: Wrapper
    id: str
    substance_ref: str
    strength: Quantity
    operator: CodedValue
    denominator: Quantity | None
    upper_value: str | None
    alternative: Quantity | None
    alternative_denominator: Quantity | None
    combination_atc: CodedValue | None


@dataclass(slots=True, frozen=True)
class IngredientRef:
    kind: str
    sort_order: str
    reference: str


@dataclass(slots=True, frozen=True)
class FestMedication:
    wrapper: Wrapper
    id: str
    kind: str
    name_form_strength: str
    trade_name: str | None
    atc: CodedValue | None
    short_form: CodedValue | None
    long_form: str | None
    routes: tuple[CodedValue, ...]
    ingredients: tuple[IngredientRef, ...]
    branded_refs: tuple[str, ...]
    package_refs: tuple[str, ...]


@dataclass(slots=True, frozen=True)
class InteractionMember:
    name: str
    atc: CodedValue | None
    substance_ref: str | None


@dataclass(slots=True, frozen=True)
class InteractionGroup:
    name: str | None
    members: tuple[InteractionMember, ...]


@dataclass(slots=True, frozen=True)
class Reference:
    source: str
    link: str | None


@dataclass(slots=True, frozen=True)
class FestInteraction:
    wrapper: Wrapper
    id: str
    relevance: CodedValue
    consequence: str
    mechanism: str | None
    evidence: CodedValue
    handling: str | None
    situation: str | None
    display_rules: tuple[CodedValue, ...]
    references: tuple[Reference, ...]
    groups: tuple[InteractionGroup, ...]


@dataclass(slots=True, frozen=True)
class FestNotEvaluated:
    wrapper: Wrapper
    atc: CodedValue
    id: str | None


@dataclass(slots=True)
class FestCatalog:
    branded: list[FestMedication] = field(default_factory=list)
    generic: list[FestMedication] = field(default_factory=list)
    substances: list[FestSubstance] = field(default_factory=list)
    strengths: list[FestSubstanceStrength] = field(default_factory=list)
    interactions: list[FestInteraction] = field(default_factory=list)
    not_evaluated: list[FestNotEvaluated] = field(default_factory=list)
