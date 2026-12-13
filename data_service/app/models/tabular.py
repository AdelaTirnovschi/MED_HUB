from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class AnmdmrMedication:
    source_row: int
    cim: str
    trade_name: str
    dci: str
    pharmaceutical_form: str
    concentration: str | None
    atc_code: str | None
    source_update_date: str | None
    package: str | None
    authorization_package_ref: str | None


@dataclass(slots=True, frozen=True)
class EmaSubstanceName:
    source_record: int
    sms_id: str
    name: str
    preferred: bool
    language: str
    domain: str
    status: str
    name_source: str | None
    substance_type: str | None
    created_date: str | None
    updated_date: str | None
    parent_substance: str | None
    replacement_substance: str | None
