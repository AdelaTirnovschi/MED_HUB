from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import psycopg

from app.config import source_paths
from app.interactions import process
from app.persistence import Busy, begin, digest, interaction_rows, load, product_rows, variant_id
from app.pipeline.etl import CONTRACT, fingerprints, pipeline
from app.translation import CONTRACT as TEXT_CONTRACT, translate
from test_interactions import knowledge
from test_matching import fixture


class Pipeline(unittest.TestCase):
    def setUp(self):
        authorization = patch.dict(os.environ, MEDHUB_TRANSLATION_AUTHORIZED="no")
        authorization.start()
        self.addCleanup(authorization.stop)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = source_paths(self.root)
        for path in (self.config.anmdmr, self.config.ema, self.config.fest):
            path.write_bytes(b"fixture")
        self.catalog, fest = knowledge()
        self.rules = process(self.catalog, fest)
        self.translations = translate(self.rules, self.root / "cache")
        self.sources = {"a": dict(filename="file", sha256="hash", declared=[])}

    def test_identity(self):
        first = fingerprints(self.config)
        self.config.anmdmr.write_bytes(b"other")
        self.assertNotEqual(first, fingerprints(self.config))
        row = self.catalog.products[0].source
        self.assertEqual(variant_id(row), variant_id(replace(row, source_row=100, trade_name="other")))
        self.assertEqual(variant_id(row), variant_id(replace(row, package="other")))
        self.assertEqual(variant_id(row), variant_id(replace(row, package=None)))
        self.assertNotEqual(variant_id(row), variant_id(replace(row, authorization_package_ref=None)))
        rows, keys = product_rows("v", self.catalog)
        self.assertEqual(len(keys), 2)
        self.assertEqual(len(rows["composition"]), 3)

    def test_optional_evidence(self):
        first = self.catalog.products[0]
        self.catalog.products[0] = replace(first, links=(), atc_status="unknown",
                                           source=replace(first.source, package=None, authorization_package_ref=None))
        rows, keys = product_rows("v", self.catalog)
        self.assertEqual(len(rows["fest_substance"]), 2)
        self.assertEqual(len(rows["matching"]), 2)
        self.assertEqual(len(keys), 2)
        self.assertNotEqual(digest([CONTRACT, self.sources]), digest(["medhub-v3", self.sources]))
        self.catalog.products[0] = replace(first, fest_ids=(("b",),))
        self.assertRaisesRegex(ValueError, "composition_conflict", product_rows, "v", self.catalog)

    def test_selector_rows(self):
        rows, keys = product_rows("v", self.catalog)
        links = interaction_rows("v", self.rules, keys)
        self.assertEqual(len(links["atc_hit"]), 2)
        self.assertEqual(len(links["interaction_member"]), 6)
        self.assertEqual(links["atc_hit"][0], ("v", "A01AA01", keys[0]))

    def test_import(self):
        db = MagicMock()
        cur = db.cursor.return_value.__enter__.return_value
        cur.executemany.side_effect = lambda sql, rows: setattr(cur, "rowcount", len(rows))
        args = (db, uuid4(), "v", "c", self.sources, self.catalog, self.rules, self.translations)
        self.assertTrue(load(*args))
        calls = cur.executemany.call_args_list
        for sql, rows in (call.args for call in calls):
            for row in rows:
                self.assertEqual(sql.count("%s"), len(row))
        db.execute.return_value.fetchone.return_value = None
        cur.reset_mock()
        cur.fetchone.return_value = ("c",)
        cur.fetchall.return_value = [("a", "hash")]
        self.assertFalse(load(*args))
        self.assertEqual(cur.executemany.call_count, 2)
        old = cur.executemany.call_args_list[0].args[1][0]
        self.translations.texts[old[0]] = replace(self.translations.texts[old[0]],
                                                 translated="fixture", status="automatic")
        self.assertFalse(load(*args))
        revised = cur.executemany.call_args_list[-2].args[1][0]
        self.assertEqual(old[0], revised[0])
        self.assertNotEqual(old[1], revised[1])
        cur.fetchall.return_value = [("a", "different")]
        self.assertRaisesRegex(ValueError, "version_conflict", load, *args)

    def test_failure(self):
        db = MagicMock()
        data = fixture()
        data.ema.diagnostics.missing["name"] += 1
        message = "private password=secret-value\nforged log entry"
        with (patch("app.pipeline.etl.REPORTS", self.root),
              patch("app.pipeline.etl.run_extraction", return_value=data),
              patch("app.pipeline.etl.load", side_effect=ValueError(message)),
              self.assertLogs("medhub", level="ERROR") as logs):
            result = pipeline(self.config, "load", (db, uuid4()))
        self.assertIn("stage=load error=unexpected_error", logs.output[0])
        self.assertNotIn("secret-value", str(logs.output))
        self.assertNotIn("forged log entry", str(logs.output))
        self.assertTrue(all(record.exc_info is None for record in logs.records))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["extraction"]["ema"]["missing"], {"name": 1})
        self.assertEqual(result["error"], "unexpected_error")
        self.assertEqual(result["stage"], "load")
        self.assertNotIn("private", str(result))
        self.assertIs(db.transaction.return_value.__exit__.call_args.args[0], ValueError)
        db.close.assert_called_once()

    def test_changed_source(self):
        db = MagicMock()
        with (patch("app.pipeline.etl.REPORTS", self.root),
              patch("app.pipeline.etl.run_extraction", return_value=fixture()),
              patch("app.pipeline.etl.load", return_value=True),
              patch("app.pipeline.etl.fingerprints", side_effect=[dict.fromkeys(("anmdmr", "ema", "fest"), "x"),
                                                                  dict.fromkeys(("anmdmr", "ema", "fest"), "y")])):
            result = pipeline(self.config, "load", (db, uuid4()))
        self.assertEqual(result["error"], "source_changed")
        self.assertIs(db.transaction.return_value.__exit__.call_args.args[0], ValueError)

    def test_failed_commit(self):
        db = MagicMock()
        db.transaction.return_value.__exit__.side_effect = psycopg.OperationalError
        with (patch("app.pipeline.etl.REPORTS", self.root),
              patch("app.pipeline.etl.run_extraction", return_value=fixture()),
              patch("app.pipeline.etl.load", return_value=True)):
            result = pipeline(self.config, "load", (db, uuid4()))
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("result", result)

    def test_connection_lost(self):
        db = MagicMock()
        db.execute.side_effect = psycopg.OperationalError("private")
        with patch("app.pipeline.etl.REPORTS", self.root):
            report = pipeline(self.config, "load", (db, uuid4()))
        self.assertEqual(report["database_state"], "unconfirmed")
        self.assertEqual(report["error"], "database_error")
        self.assertEqual(report["status"], "failed")
        self.assertNotIn("private", str(report))
        db.close.assert_called_once()

    def test_recovery(self):
        db = MagicMock()
        with patch("app.persistence.connect", return_value=db):
            begin()
        sql = db.execute.call_args_list[1].args[0]
        self.assertIn("status='failed'", sql)
        self.assertIn("report=report ||", sql)
        self.assertIn("'status','failed'", sql)
        db.execute.return_value.fetchone.return_value = (False,)
        with patch("app.persistence.connect", return_value=db):
            self.assertRaises(Busy, begin)
        db.close.assert_called_once()

    @unittest.skipUnless(os.getenv("MEDHUB_TEST_DATABASE_URL"), "PostgreSQL test unavailable")
    def test_postgres_translation_versions(self):
        previous = "azure:3.0:nb:ro:v1"
        with patch("app.translation.CONTRACT", previous):
            legacy = translate(self.rules, self.root / "legacy")
        versions = {}
        with psycopg.connect(os.environ["MEDHUB_TEST_DATABASE_URL"], autocommit=True) as db:
            with db.transaction(force_rollback=True):
                for contract, provider, texts in (("medhub-v3", previous, legacy),
                                                   (CONTRACT, TEXT_CONTRACT, self.translations)):
                    version = digest([contract, str(self.root)])
                    run = uuid4()
                    db.execute("INSERT INTO etl_run(id,status,stage) VALUES (%s,'running','load')", (run,))
                    with patch("app.persistence.CONTRACT", provider):
                        load(db, run, version, contract, self.sources, self.catalog, self.rules, texts)
                    db.execute("""UPDATE etl_run SET version=%s,status='succeeded',finished_at=now()
                                  WHERE id=%s""", (version, run))
                    versions[version] = (run, provider, texts)
                for version, (run, provider, texts) in versions.items():
                    rows = db.execute("""SELECT r.rule,r.field,r.digest,o.contract,t.status
                                         FROM rule_text r JOIN original_text o ON o.digest=r.digest
                                         JOIN run_translation rt ON rt.digest=r.digest
                                         JOIN translation t ON (t.digest,t.revision)=(rt.digest,rt.revision)
                                         WHERE r.version=%s AND rt.run=%s""", (version, run)).fetchall()
                    self.assertCountEqual(rows, [(*field, key, provider, texts.texts[key].status)
                                                 for field, key in texts.fields.items()])
                self.assertFalse(legacy.texts.keys() & self.translations.texts.keys())

    @unittest.skipUnless(os.getenv("MEDHUB_TEST_DATABASE_URL"), "PostgreSQL test unavailable")
    def test_postgres_member_hit(self):
        catalog, fest = knowledge()
        combo = catalog.products[1]
        catalog.products.append(replace(combo, source=replace(combo.source, cim="other", atc_code=None),
                                        links=(), atc_status="unknown"))
        rule = fest.interactions[0]
        group = rule.groups[0]
        missing = replace(group.members[0], atc=replace(group.members[0].atc, value="A01AA02"))
        fest.interactions[0] = replace(rule, groups=(replace(group, members=group.members + (missing,)),
                                                     rule.groups[1]))
        rules = process(catalog, fest)
        translations = translate(rules, self.root / "member_cache")
        expected = []
        for selected in rules.rules:
            for g, group in enumerate(selected.groups):
                for m, hits in enumerate(group):
                    member = selected.rule.groups[g].members[m]
                    scope = "atc" if member.atc else "direct"
                    for hit in hits:
                        product = catalog.products[hit.product]
                        expected.append((selected.rule.id, g, m, variant_id(product.source), hit.ingredient, scope))
        self.assertTrue(expected)
        version, run = uuid4().hex, uuid4()
        with psycopg.connect(os.environ["MEDHUB_TEST_DATABASE_URL"], autocommit=True) as db:
            with db.transaction(force_rollback=True):
                db.execute("INSERT INTO etl_run(id,status,stage) VALUES (%s,'running','load')", (run,))
                load(db, run, version, CONTRACT, self.sources, catalog, rules, translations)
                actual = db.execute("""SELECT rule,group_position,member_position,product,ingredient,scope
                                       FROM member_hit WHERE version=%s""", (version,)).fetchall()
                self.assertCountEqual(actual, expected)

    @unittest.skipUnless(os.getenv("MEDHUB_TEST_DATABASE_URL"), "PostgreSQL test unavailable")
    def test_postgres(self):
        url = os.environ["MEDHUB_TEST_DATABASE_URL"]
        with patch.dict(os.environ, MEDHUB_DATABASE_URL=url):
            db, run = begin()
            with db:
                self.assertRaises(Busy, begin)
                version = uuid4().hex
                args = (db, run, version, "c", self.sources, self.catalog, self.rules, self.translations)
                with self.assertRaises(psycopg.errors.ForeignKeyViolation), db.transaction():
                    load(*args)
                    db.execute("""INSERT INTO product(version,id,atc,atc_status,source,positions,evidence)
                                  VALUES (%s,'bad','a','unknown','{}',ARRAY[1],'{}')""", (version,))
                self.assertIsNone(db.execute("SELECT version FROM catalog WHERE version=%s", (version,)).fetchone())
                with db.transaction():
                    self.assertTrue(load(*args))
                    db.execute("UPDATE etl_run SET status='succeeded',finished_at=now(),version=%s WHERE id=%s",
                               (version, run))
                self.assertEqual(db.execute("SELECT status FROM catalog WHERE version=%s", (version,)).fetchone(),
                                 ("candidate",))
            db, run = begin()
            with db, db.transaction():
                self.assertFalse(load(db, run, *args[2:]))
                db.execute("UPDATE etl_run SET status='succeeded',finished_at=now(),version=%s WHERE id=%s",
                           (version, run))
                with self.assertRaises(psycopg.errors.UniqueViolation), db.transaction():
                    db.execute("INSERT INTO catalog(version,contract) VALUES (%s,'c')", (version,))
