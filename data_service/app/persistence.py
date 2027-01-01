from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256
import json
import os
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from .matching import Catalog, compare_doses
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
            db.execute("""UPDATE etl_run SET status='failed',finished_at=now(),error='interrupted',
                          report=report || jsonb_build_object('run_id',id,'stage',stage,'status','failed',
                                                              'error','interrupted')
                          WHERE status='running'""")
            run = uuid4()
            db.execute("INSERT INTO etl_run(id,status,stage,report) VALUES (%s,'running','extract',%s)",
                       (run, Jsonb({"run_id": str(run), "stage": "extract", "status": "running"})))
        return db, run
    except Exception:
        db.close()
        raise


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def variant_id(row):
    return digest([row.cim, row.authorization_package_ref])


def product_rows(version, catalog: Catalog):
    rows = defaultdict(list)
    keys = []
    names = {}
    seen = set()
    fest_ids = set()
    products = {}
    strengths = {}
    for product in catalog.products:
        row = product.source
        key = variant_id(row)
        if key in seen:
            raise ValueError("variant_conflict")
        seen.add(key)
        keys.append(key)
        rows["variant"].append((key, row.cim, row.authorization_package_ref))
        rows["product"].append((version, key, row.atc_code, product.atc_status, Jsonb(asdict(row)),
                                list(product.rows), Jsonb({"formulation": product.formulation,
                                                         "fest_atcs": product.fest_atcs,
                                                         "concentrations": product.concentrations})))
        for i, name in enumerate(product.names):
            names[name.source_record] = name
            for sid in product.fest_ids[i]:
                if catalog.identities[sid].sms_id != name.sms_id:
                    raise ValueError("composition_conflict")
                fest_ids.add(sid)
            rows["composition"].append((version, key, i, name.sms_id, name.source_record))
        positions = {n.sms_id: i for i, n in enumerate(product.names)}
        for link in product.links:
            if link.product.atc.value != row.atc_code or len(link.ingredients) != len(positions):
                raise ValueError("composition_conflict")
            previous = products.setdefault(link.product.id, link.product)
            if previous != link.product:
                raise ValueError("conflicting_source_ids")
            comparison = compare_doses(product, link)
            for ingredient in link.ingredients:
                sub, name, strength = ingredient.substance, ingredient.name, ingredient.strength
                i = positions[name.sms_id]
                if sub.id not in product.fest_ids[i] or catalog.substances[sub.id] != sub:
                    raise ValueError("composition_conflict")
                if strength:
                    if strength.substance_ref != sub.id or strengths.setdefault(strength.id, strength) != strength:
                        raise ValueError("composition_conflict")
                rows["matching"].append((version, key, link.product.id, i, sub.id,
                                         strength.id if strength else None, name.sms_id, comparison))
    for sid in sorted(fest_ids):
        name = catalog.identities[sid]
        names[name.source_record] = name
        rows["fest_substance"].append((version, sid, name.sms_id, name.source_record,
                                       Jsonb(asdict(catalog.substances[sid]))))
    for item in strengths.values():
        rows["fest_strength"].append((version, item.id, item.substance_ref, Jsonb(asdict(item))))
    for item in products.values():
        rows["fest_product"].append((version, item.id, Jsonb(asdict(item))))
    rows["substance"] = [(sms,) for sms in sorted({name.sms_id for name in names.values()})]
    for pos, name in names.items():
        rows["sms_name"].append((version, pos, name.sms_id, Jsonb(asdict(name))))
    return rows, keys


def interaction_rows(version, knowledge: Knowledge, keys):
    rows = defaultdict(list)
    selectors = set()
    for selected in knowledge.rules:
        rule = selected.rule
        base = (version, rule.id)
        metadata = {k: v for k, v in asdict(rule).items()
                    if k in ("wrapper", "relevance", "evidence")}
        rows["interaction"].append((*base, selected.status, selected.context, Jsonb(metadata)))
        for g, group in enumerate(rule.groups):
            rows["interaction_group"].append((*base, g, group.name))
            for m, member in enumerate(group.members):
                atc = member.atc
                rows["interaction_member"].append((*base, g, m, member.name, atc.value if atc else None,
                                                   member.substance_ref, Jsonb(asdict(atc)) if atc else None,
                                                   (g, m) not in selected.unresolved))
                if atc and atc.value not in selectors and selected.groups[g][m]:
                    selectors.add(atc.value)
                    for hit in selected.groups[g][m]:
                        rows["atc_hit"].append((version, atc.value, keys[hit.product]))
        for i, ref in enumerate(rule.references):
            rows["bibliography"].append((*base, i, ref.source, ref.link))
        for i, code in enumerate(rule.display_rules):
            rows["display_rule"].append((*base, i, Jsonb(asdict(code))))
    for item in knowledge.not_evaluated:
        rows["not_evaluated"].append((version, item.wrapper.id, item.atc.value, Jsonb(asdict(item))))
    return rows


INSERTS = {
    "variant": """INSERT INTO variant(id,cim,app_ref) VALUES (%s,%s,%s)
                  ON CONFLICT (id) DO UPDATE SET cim=EXCLUDED.cim
                  WHERE variant.cim=EXCLUDED.cim AND variant.app_ref IS NOT DISTINCT FROM EXCLUDED.app_ref""",
    "product": "INSERT INTO product(version,id,atc,atc_status,source,positions,evidence) VALUES (%s,%s,%s,%s,%s,%s,%s)",
    "substance": "INSERT INTO substance(sms) VALUES (%s) ON CONFLICT (sms) DO NOTHING",
    "sms_name": "INSERT INTO sms_name(version,position,sms,source) VALUES (%s,%s,%s,%s)",
    "composition": "INSERT INTO composition(version,product,position,sms,name_position) VALUES (%s,%s,%s,%s,%s)",
    "fest_substance": "INSERT INTO fest_substance(version,id,sms,name_position,source) VALUES (%s,%s,%s,%s,%s)",
    "fest_strength": "INSERT INTO fest_strength(version,id,substance,source) VALUES (%s,%s,%s,%s)",
    "fest_product": "INSERT INTO fest_product(version,id,source) VALUES (%s,%s,%s)",
    "matching": """INSERT INTO matching(version,product,fest_product,position,substance,strength,sms,dose_status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
    "interaction": "INSERT INTO interaction(version,id,status,context,source) VALUES (%s,%s,%s,%s,%s)",
    "interaction_group": "INSERT INTO interaction_group(version,rule,position,name) VALUES (%s,%s,%s,%s)",
    "interaction_member": """INSERT INTO interaction_member(version,rule,group_position,position,name,atc,
                             substance_ref,code,resolved) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
    "atc_hit": "INSERT INTO atc_hit(version,selector,product) VALUES (%s,%s,%s)",
    "bibliography": "INSERT INTO bibliography(version,rule,position,source,link) VALUES (%s,%s,%s,%s,%s)",
    "display_rule": "INSERT INTO display_rule(version,rule,position,code) VALUES (%s,%s,%s,%s)",
    "not_evaluated": "INSERT INTO not_evaluated(version,wrapper,atc,source) VALUES (%s,%s,%s,%s)",
}


def load(db, run, version, contract, sources, catalog, knowledge, translations: Translations):
    if catalog.report["conflicts"] or any(v == "invalid_rule" for v in knowledge.report["issues"].values()):
        raise ValueError("conflicting_source_ids")
    created = db.execute("""INSERT INTO catalog(version,contract) VALUES (%s,%s)
                            ON CONFLICT (version) DO NOTHING RETURNING version""", (version, contract)).fetchone()
    with db.cursor() as cur:
        if not created:
            cur.execute("SELECT contract FROM catalog WHERE version=%s", (version,))
            if cur.fetchone() != (contract,):
                raise ValueError("version_conflict")
            cur.execute("SELECT source,digest FROM source_version WHERE version=%s", (version,))
            if dict(cur.fetchall()) != {name: info["sha256"] for name, info in sources.items()}:
                raise ValueError("version_conflict")
        if created:
            cur.executemany("INSERT INTO source_version(version,source,filename,digest,declared) VALUES (%s,%s,%s,%s,%s)", [
                (version, name, info["filename"], info["sha256"], Jsonb(info["declared"]))
                for name, info in sources.items()])
            rows, keys = product_rows(version, catalog)
            rows.update(interaction_rows(version, knowledge, keys))
            for table, sql in INSERTS.items():
                for offset in range(0, len(rows[table]), 2000):
                    batch = rows[table][offset:offset + 2000]
                    cur.executemany(sql, batch)
                    if table == "variant" and cur.rowcount != len(batch):
                        raise ValueError("variant_conflict")
            cur.executemany("""INSERT INTO original_text(digest,contract,original) VALUES (%s,%s,%s)
                               ON CONFLICT (digest) DO UPDATE SET digest=EXCLUDED.digest
                               WHERE original_text.original=EXCLUDED.original AND original_text.contract=EXCLUDED.contract""",
                            [(k, CONTRACT, t.original) for k, t in translations.texts.items()])
            if translations.texts and cur.rowcount != len(translations.texts):
                raise ValueError("text_conflict")
            cur.executemany("INSERT INTO rule_text(version,rule,field,digest) VALUES (%s,%s,%s,%s)",
                            [(version, *key, value) for key, value in translations.fields.items()])
        revisions = []
        for key, item in translations.texts.items():
            revisions.append((key, digest(asdict(item)), item.status, item.translated, Jsonb(item.flags),
                              item.reviewer, item.reviewed_at, item.reviewed_version))
        cur.executemany("""INSERT INTO translation(digest,revision,status,translated,flags,reviewer,reviewed_at,reviewed_version)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (digest,revision) DO UPDATE SET revision=EXCLUDED.revision
                           WHERE translation.status=EXCLUDED.status AND translation.flags=EXCLUDED.flags
                           AND translation.translated IS NOT DISTINCT FROM EXCLUDED.translated
                           AND translation.reviewer IS NOT DISTINCT FROM EXCLUDED.reviewer
                           AND translation.reviewed_at IS NOT DISTINCT FROM EXCLUDED.reviewed_at
                           AND translation.reviewed_version IS NOT DISTINCT FROM EXCLUDED.reviewed_version""",
                        revisions)
        if revisions and cur.rowcount != len(revisions):
            raise ValueError("translation_conflict")
        cur.executemany("INSERT INTO run_translation(run,digest,revision) VALUES (%s,%s,%s)",
                        [(run, r[0], r[1]) for r in revisions])
    return bool(created)
