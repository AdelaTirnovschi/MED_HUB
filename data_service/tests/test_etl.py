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
from app.persistence import Busy, begin, load, product_rows, variant_id
from app.pipeline.etl import fingerprints, pipeline
from app.translation import translate
from test_interactions import knowledge
from test_matching import fixture


class Pipeline(unittest.TestCase):
    def setUp(self):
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
        self.assertNotEqual(variant_id(row), variant_id(replace(row, package="other")))
        self.assertRaises(ValueError, variant_id, replace(row, package=None))
        rows, keys = product_rows("v", self.catalog)
        self.assertEqual(len(keys), 2)
        self.assertEqual(len(rows["composition"]), 3)

    def test_import(self):
        db = MagicMock()
        cur = db.cursor.return_value.__enter__.return_value
        args = (db, uuid4(), "v", "c", self.sources, self.catalog, self.rules, self.translations)
        self.assertTrue(load(*args))
        calls = cur.executemany.call_args_list
        for sql, rows in (call.args for call in calls):
            for row in rows:
                self.assertEqual(sql.count("%s"), len(row))
        db.execute.return_value.fetchone.return_value = None
        cur.reset_mock()
        self.assertFalse(load(*args))
        self.assertEqual(cur.executemany.call_count, 2)

    def test_failure(self):
        db = MagicMock()
        data = fixture()
        data.ema.diagnostics.missing["name"] += 1
        with (patch("app.pipeline.etl.REPORTS", self.root),
              patch("app.pipeline.etl.run_extraction", return_value=data),
              patch("app.pipeline.etl.load", side_effect=ValueError("private"))):
            result = pipeline(self.config, "load", (db, uuid4()))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["extraction"]["ema"]["missing"], {"name": 1})
        self.assertEqual(result["error"], "ValueError")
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
                    db.execute("INSERT INTO product VALUES (%s,'bad','a','{}',ARRAY[1],'{}')", (version,))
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
