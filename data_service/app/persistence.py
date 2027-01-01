from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256
import json
import os
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from .matching import Catalog
from .interactions import Knowledge
from .translation import CONTRACT, Translations


class Busy(Exception):
    pass


class Unavailable(Exception):
    pass


def connect():
    dsn = os.getenv("MEDHUB_DATABASE_URL")
    if not dsn:
        raise Unavailable("database_missing")
    return psycopg.connect(dsn, autocommit=True, connect_timeout=5)


def begin():
    db = connect()
    try:
        if not db.execute("SELECT pg_try_advisory_lock(774421501)").fetchone()[0]:
            raise Busy
        with db.transaction():
            db.execute("""UPDATE etl_run SET status='failed',finished_at=now(),error='interrupted'
                          WHERE status='running'""")
            run = uuid4()
            db.execute("INSERT INTO etl_run(id,status,stage) VALUES (%s,'running','extract')", (run,))
        return db, run
    except Exception:
        db.close()
        raise


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def variant_id(row):
    if not row.package or not row.authorization_package_ref:
        raise ValueError("variant_identity_unknown")
    return digest([row.cim, row.authorization_package_ref, row.package])


def product_rows(version, catalog: Catalog):
    rows = defaultdict(list)
    keys = []
    names = {}
    seen = set()
    for product in catalog.products:
        row = product.source
        key = variant_id(row)
        if key in seen:
            raise ValueError("variant_conflict")
        seen.add(key)
        keys.append(key)
        rows["variant"].append((key, row.cim, row.authorization_package_ref, row.package))
        rows["product"].append((version, key, row.atc_code, Jsonb(asdict(row)), list(product.rows),
                                Jsonb({"formulation": product.formulation, "atc_status": product.atc_status})))
        for i, name in enumerate(product.names):
            names[name.source_record] = name
            rows["composition"].append((version, key, i, name.sms_id, name.source_record))
        for link in product.links:
            rows["fest_product"].append((version, link.product.id, Jsonb(asdict(link.product))))
            positions = {n.sms_id: i for i, n in enumerate(product.names)}
            for ingredient in link.ingredients:
                sub, name, strength = ingredient.substance, ingredient.name, ingredient.strength
                if strength is None:
                    continue
                i = positions[name.sms_id]
                if name.sms_id != product.names[i].sms_id or strength.substance_ref != sub.id:
                    raise ValueError("composition_conflict")
                names[name.source_record] = name
                rows["fest_substance"].append((version, sub.id, name.sms_id, name.source_record,
                                               Jsonb(asdict(sub))))
                rows["fest_strength"].append((version, strength.id, sub.id, Jsonb(asdict(strength))))
                rows["matching"].append((version, key, link.product.id, i, sub.id, strength.id))
    for pos, name in names.items():
        rows["substance"].append((name.sms_id,))
        rows["sms_name"].append((version, pos, name.sms_id, Jsonb(asdict(name))))
    return rows, keys


def interaction_rows(version, knowledge: Knowledge, keys):
    rows = defaultdict(list)
    for selected in knowledge.rules:
        rule = selected.rule
        base = (version, rule.id)
        metadata = {k: v for k, v in asdict(rule).items()
                    if k in ("wrapper", "relevance", "evidence")}
        rows["interaction"].append((*base, selected.status, Jsonb(metadata)))
        for g, group in enumerate(rule.groups):
            rows["interaction_group"].append((*base, g, group.name))
            for m, member in enumerate(group.members):
                atc = member.atc
                rows["interaction_member"].append((*base, g, m, member.name, atc.value if atc else None,
                                                   member.substance_ref, Jsonb(asdict(atc)) if atc else None,
                                                   (g, m) not in selected.unresolved))
                for hit in selected.groups[g][m]:
                    rows["member_hit"].append((*base, g, m, keys[hit.product], hit.ingredient))
        for i, ref in enumerate(rule.references):
            rows["bibliography"].append((*base, i, ref.source, ref.link))
        for i, code in enumerate(rule.display_rules):
            rows["display_rule"].append((*base, i, Jsonb(asdict(code))))
    for item in knowledge.not_evaluated:
        rows["not_evaluated"].append((version, item.wrapper.id, item.atc.value, Jsonb(asdict(item))))
    return rows


INSERTS = {
    "variant": "INSERT INTO variant VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
    "product": "INSERT INTO product VALUES (%s,%s,%s,%s,%s,%s)",
    "substance": "INSERT INTO substance VALUES (%s) ON CONFLICT DO NOTHING",
    "sms_name": "INSERT INTO sms_name VALUES (%s,%s,%s,%s)",
    "composition": "INSERT INTO composition VALUES (%s,%s,%s,%s,%s)",
    "fest_substance": "INSERT INTO fest_substance VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
    "fest_strength": "INSERT INTO fest_strength VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
    "fest_product": "INSERT INTO fest_product VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
    "matching": "INSERT INTO matching VALUES (%s,%s,%s,%s,%s,%s)",
    "interaction": "INSERT INTO interaction VALUES (%s,%s,%s,%s)",
    "interaction_group": "INSERT INTO interaction_group VALUES (%s,%s,%s,%s)",
    "interaction_member": "INSERT INTO interaction_member VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    "member_hit": "INSERT INTO member_hit VALUES (%s,%s,%s,%s,%s,%s)",
    "bibliography": "INSERT INTO bibliography VALUES (%s,%s,%s,%s,%s)",
    "display_rule": "INSERT INTO display_rule VALUES (%s,%s,%s,%s)",
    "not_evaluated": "INSERT INTO not_evaluated VALUES (%s,%s,%s,%s)",
}


def load(db, run, version, contract, sources, catalog, knowledge, translations: Translations):
    if catalog.report["conflicts"] or any(v == "invalid_rule" for v in knowledge.report["issues"].values()):
        raise ValueError("conflicting_source_ids")
    created = db.execute("""INSERT INTO catalog(version,contract) VALUES (%s,%s)
                            ON CONFLICT DO NOTHING RETURNING version""", (version, contract)).fetchone()
    with db.cursor() as cur:
        if created:
            cur.executemany("INSERT INTO source_version VALUES (%s,%s,%s,%s,%s)", [
                (version, name, info["filename"], info["sha256"], Jsonb(info["declared"]))
                for name, info in sources.items()])
            rows, keys = product_rows(version, catalog)
            rows.update(interaction_rows(version, knowledge, keys))
            for table, sql in INSERTS.items():
                if rows[table]:
                    cur.executemany(sql, rows[table])
            cur.executemany("INSERT INTO original_text VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(k, CONTRACT, t.original) for k, t in translations.texts.items()])
            cur.executemany("INSERT INTO rule_text VALUES (%s,%s,%s,%s)",
                            [(version, *key, value) for key, value in translations.fields.items()])
        revisions = []
        for key, item in translations.texts.items():
            revisions.append((key, digest(asdict(item)), item.status, item.translated, Jsonb(item.flags),
                              item.reviewer, item.reviewed_at, item.reviewed_version))
        cur.executemany("INSERT INTO translation VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        revisions)
        cur.executemany("INSERT INTO run_translation VALUES (%s,%s,%s)",
                        [(run, r[0], r[1]) for r in revisions])
    return bool(created)
