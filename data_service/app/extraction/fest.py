from pathlib import Path
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from lxml import etree

from ..models.extraction import Batch, Diagnostics, ExtractionError, InvalidRecord
from ..models.fest import FestCatalog, FestNotEvaluated, Wrapper
from .fest_payloads import (
    F, M, coded, interaction, leaf, medication, optional_text, required, strength, substance, text,
)

MEMBER = "fest251.xml"
MAX_XML_BYTES = 256 * 1024 * 1024
SECTIONS = {
    M + "KatLegemiddelMerkevare": (M + "OppfLegemiddelMerkevare", (F + "LegemiddelMerkevare",)),
    M + "KatLegemiddelVirkestoff": (M + "OppfLegemiddelVirkestoff", (F + "LegemiddelVirkestoff",)),
    M + "KatVirkestoff": (M + "OppfVirkestoff", (F + "Virkestoff", F + "VirkestoffMedStyrke")),
    M + "KatInteraksjon": (M + "OppfInteraksjon", (M + "Interaksjon", M + "InteraksjonIkkeVurdert")),
}
METADATA = {M + "Id", M + "Tidspunkt", M + "Status"}


def collect(node: etree._Element, wrapper: Wrapper, catalog: FestCatalog, report: Diagnostics) -> None:
    if node.tag in (F + "LegemiddelMerkevare", F + "LegemiddelVirkestoff"):
        product = medication(node, wrapper)
        branded = node.tag == F + "LegemiddelMerkevare"
        (catalog.branded if branded else catalog.generic).append(product)
        if product.atc is None:
            report.missing[f"{product.kind}/Atc"] += 1
        if not product.ingredients:
            report.missing[f"{product.kind}/composition"] += 1
    elif node.tag == F + "Virkestoff":
        item = substance(node, wrapper)
        catalog.substances.append(item)
        if item.english_name is None:
            report.missing["NavnEngelsk"] += 1
    elif node.tag == F + "VirkestoffMedStyrke":
        catalog.strengths.append(strength(node, wrapper))
    elif node.tag == M + "Interaksjon":
        rule = interaction(node, wrapper)
        catalog.interactions.append(rule)
        for key, value in (("Handtering", rule.handling), ("Situasjonskriterium", rule.situation),
                           ("Interaksjonsmekanisme", rule.mechanism)):
            if value is None:
                report.missing[key] += 1
    elif node.tag == M + "InteraksjonIkkeVurdert":
        catalog.not_evaluated.append(FestNotEvaluated(
            wrapper, coded(required(node, M + "Atc")), optional_text(node, M + "Id"),
        ))


def read_wrapper(node: etree._Element, section: str, catalog: FestCatalog,
                 report: Diagnostics, seen: set[str]) -> None:
    report.read += 1
    location = f"wrapper {report.read}, XML line {node.sourceline}"
    wrapper_tag, allowed = SECTIONS[section]
    try:
        if node.tag != wrapper_tag:
            raise InvalidRecord(f"Unexpected wrapper {node.tag}")
        wrapper_id = text(node, M + "Id")
        location += f", Id={wrapper_id}"
        payloads = [child for child in node if child.tag not in METADATA]
        if len(payloads) != 1 or payloads[0].tag not in allowed:
            raise InvalidRecord(f"Unexpected payload(s): {[p.tag for p in payloads]}")
        payload = payloads[0]
        seen.add(payload.tag)
        wrapper = Wrapper(wrapper_id, text(node, M + "Tidspunkt"), coded(required(node, M + "Status")))
        collect(payload, wrapper, catalog, report)
    except InvalidRecord as exc:
        report.rejections.append(f"{location}: {exc}")


def read_catalog(stream: BinaryIO, catalog: FestCatalog, report: Diagnostics) -> str:
    parser = etree.iterparse(
        stream, events=("start", "end"), resolve_entities=False, no_network=True,
        load_dtd=False, recover=False, huge_tree=False, remove_comments=True, remove_pis=True,
    )
    root = next(parser)[1]
    if root.tag != M + "FEST" or root.getroottree().docinfo.doctype:
        raise ExtractionError("Expected FEST root in the m30 namespace and no DOCTYPE")
    seen = set()
    sections = set()
    version = None
    for event, node in parser:
        if event == "start":
            if node.getparent() is not root:
                continue
            section = M + etree.QName(node).localname
            if section not in SECTIONS:
                continue
            if node.tag != section:
                raise ExtractionError(f"Unexpected namespace for section {node.tag}")
            if section in sections:
                raise ExtractionError(
                    f"Duplicate FEST section {section}, XML line {node.sourceline}"
                )
            sections.add(section)
            continue
        if node is root:
            continue
        parent = node.getparent()
        if parent is root:
            if node.tag == M + "HentetDato":
                if version is not None:
                    raise ExtractionError("Repeated HentetDato")
                version = leaf(node)
        elif parent.getparent() is root:
            if parent.tag in SECTIONS:
                read_wrapper(node, parent.tag, catalog, report, seen)
        else:
            continue
        # Release completed wrappers in ignored sections as well as selected ones.
        node.clear()
        while node.getprevious() is not None:
            del parent[0]
    missing = {tag for _, tags in SECTIONS.values() for tag in tags} - seen
    if missing:
        detail = report.rejections[0] if report.rejections else "Check section and namespace"
        raise ExtractionError(f"Missing payload types {sorted(missing)}. {detail}")
    if version is None:
        raise ExtractionError("Missing HentetDato")
    return version


def extract_fest(path: Path, *, max_xml_bytes: int = MAX_XML_BYTES) -> Batch[FestCatalog]:

    report = Diagnostics()
    catalog = FestCatalog()
    try:
        with ZipFile(path) as archive:
            members = [item for item in archive.infolist() if item.filename == MEMBER]
            if len(members) != 1:
                raise ExtractionError(f"Expected one {MEMBER} member, found {len(members)}")
            member = members[0]
            if not 0 < member.file_size <= max_xml_bytes:
                raise ExtractionError(f"XML size {member.file_size} outside 1..{max_xml_bytes}")
            with archive.open(member) as stream:
                version = read_catalog(stream, catalog, report)
    except (OSError, EOFError, BadZipFile, ZlibError, RuntimeError, etree.XMLSyntaxError,
            InvalidRecord, ExtractionError) as exc:
        raise ExtractionError(f"FEST {path.name}, after {report.read} wrappers: {exc}") from exc
    return Batch("FEST", path.name, catalog, report, (version,), MEMBER)
