

from collections.abc import Iterator

from lxml.etree import _Element as Element

from ..models.extraction import InvalidRecord
from ..models.fest import (
    CodedValue, FestInteraction, FestMedication, FestSubstance, FestSubstanceStrength,
    IngredientRef, InteractionGroup, InteractionMember, Quantity, Reference, Wrapper,
)

M = "{http://www.kith.no/xmlstds/eresept/m30/2014-12-01}"
F = "{http://www.kith.no/xmlstds/eresept/forskrivning/2014-12-01}"


def children(parent: Element, *tags: str) -> Iterator[Element]:

    patterns = ["{*}" + tag.rpartition("}")[2] for tag in tags]
    for child in parent.iterchildren(*patterns):
        if child.tag not in tags:
            raise InvalidRecord(f"Unexpected namespace for {child.tag} under {parent.tag}")
        yield child


def single(parent: Element, tag: str) -> Element | None:
    nodes = list(children(parent, tag))
    if len(nodes) > 1:
        raise InvalidRecord(f"Repeated singleton {tag}")
    return nodes[0] if nodes else None


def required(parent: Element, tag: str) -> Element:
    node = single(parent, tag)
    if node is None:
        raise InvalidRecord(f"Missing {tag}")
    return node


def leaf(node: Element) -> str:
    if len(node) or not node.text or not node.text.strip():
        raise InvalidRecord(f"Expected nonempty text in {node.tag}")
    return node.text


def text(parent: Element, tag: str) -> str:
    return leaf(required(parent, tag))


def optional_text(parent: Element, tag: str) -> str | None:
    node = single(parent, tag)
    if node is None or (not len(node) and not (node.text or "").strip()):
        return None
    return leaf(node)


def optional_attribute(node: Element, key: str) -> str | None:
    value = node.get(key)
    return value if value and value.strip() else None


def attribute(node: Element, key: str) -> str:
    value = optional_attribute(node, key)
    if value is None:
        raise InvalidRecord(f"Missing {node.tag}/@{key}")
    return value


def coded(node: Element) -> CodedValue:
    return CodedValue(attribute(node, "V"), optional_attribute(node, "DN"),
                      optional_attribute(node, "S"))


def optional_code(parent: Element, tag: str) -> CodedValue | None:
    node = single(parent, tag)
    return coded(node) if node is not None else None


def quantity(node: Element) -> Quantity:
    return Quantity(attribute(node, "V"), optional_attribute(node, "U"))


def optional_quantity(parent: Element, tag: str) -> Quantity | None:
    node = single(parent, tag)
    return quantity(node) if node is not None else None


def substance(node: Element, wrapper: Wrapper) -> FestSubstance:
    return FestSubstance(
        wrapper, text(node, F + "Id"), text(node, F + "Navn"),
        optional_text(node, F + "NavnEngelsk"),
        tuple(leaf(ref) for ref in children(node, F + "RefVirkestoff")),
    )


def strength(node: Element, wrapper: Wrapper) -> FestSubstanceStrength:
    return FestSubstanceStrength(
        wrapper, text(node, F + "Id"), text(node, F + "RefVirkestoff"),
        quantity(required(node, F + "Styrke")), coded(required(node, F + "Styrkeoperator")),
        optional_quantity(node, F + "StyrkeNevner"), optional_text(node, F + "StyrkeOvreVerdi"),
        optional_quantity(node, F + "AlternativStyrke"),
        optional_quantity(node, F + "AlternativStyrkeNevner"),
        optional_code(node, F + "AtcKombipreparat"),
    )


def medication(node: Element, wrapper: Wrapper) -> FestMedication:
    ingredients = []
    for child in children(
        node, F + "SortertVirkestoffMedStyrke", F + "SortertVirkestoffUtenStyrke"
    ):
        if child.tag == F + "SortertVirkestoffMedStyrke":
            kind = "RefVirkestoffMedStyrke"
        else:
            kind = "RefVirkestoff"
        ingredients.append(IngredientRef(kind, text(child, F + "Sortering"), text(child, F + kind)))
    routes = tuple(
        coded(route)
        for administration in children(node, F + "AdministreringLegemiddel")
        for route in children(administration, F + "Administrasjonsvei")
    )
    if node.tag == F + "LegemiddelVirkestoff":
        atc = coded(required(node, F + "Atc"))
    else:
        atc = optional_code(node, F + "Atc")
    return FestMedication(
        wrapper, text(node, F + "Id"), node.tag.removeprefix(F),
        text(node, F + "NavnFormStyrke"), optional_text(node, F + "Varenavn"),
        atc, optional_code(node, F + "LegemiddelformKort"),
        optional_text(node, F + "LegemiddelformLang"), routes, tuple(ingredients),
        tuple(leaf(ref) for ref in children(node, F + "RefLegemiddelMerkevare")),
        tuple(leaf(ref) for ref in children(node, F + "RefPakning")),
    )


def group(node: Element) -> InteractionGroup:
    members = []
    for child in children(node, M + "Substans"):
        atc = optional_code(child, M + "Atc")
        ref = optional_text(child, M + "RefVirkestoff")
        if (atc is None) == (ref is None):
            raise InvalidRecord("Interaction member needs exactly one Atc or RefVirkestoff")
        members.append(InteractionMember(text(child, M + "Substans"), atc, ref))
    if not members:
        raise InvalidRecord("Empty interaction group")
    return InteractionGroup(optional_text(node, M + "Navn"), tuple(members))


def interaction(node: Element, wrapper: Wrapper) -> FestInteraction:
    groups = tuple(group(child) for child in children(node, M + "Substansgruppe"))
    if len(groups) != 2:
        raise InvalidRecord(f"Expected two interaction groups, got {len(groups)}")
    references = []
    for child in children(node, M + "Referanse"):
        link = single(child, M + "Lenke")
        references.append(Reference(text(child, M + "Kilde"),
                                    optional_attribute(link, "V") if link is not None else None))
    return FestInteraction(
        wrapper, text(node, M + "Id"), coded(required(node, M + "Relevans")),
        text(node, M + "KliniskKonsekvens"), optional_text(node, M + "Interaksjonsmekanisme"),
        coded(required(node, M + "Kildegrunnlag")), optional_text(node, M + "Handtering"),
        optional_text(node, M + "Situasjonskriterium"),
        tuple(coded(rule) for rule in children(node, M + "Visningsregel")), tuple(references), groups,
    )
