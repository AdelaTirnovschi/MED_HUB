from datetime import datetime, timezone
import os
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import app, service
from app.persistence import Busy, Unavailable


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        app.dependency_overrides[service] = lambda: self.backend
        self.addCleanup(app.dependency_overrides.clear)
        env = patch.dict(os.environ, MEDHUB_API_TOKEN="test")
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        self.headers = {"Authorization": "Bearer test"}
        self.root = "/api/v1/imports"
        self.run_id = uuid4()

    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        self.assertEqual(self.client.get("/ready").status_code, 200)
        self.backend.ready.side_effect = Unavailable
        self.assertEqual(self.client.get("/ready").status_code, 503)
        self.assertIn(self.root, self.client.get("/openapi.json").json()["paths"])

    def test_auth(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            self.assertEqual(self.client.post(self.root, headers=headers).status_code, 401)
        with patch.dict(os.environ, MEDHUB_API_TOKEN=""):
            self.assertEqual(self.client.post(self.root, headers=self.headers).status_code, 401)
        self.backend.start.assert_not_called()

    def test_submit(self):
        self.backend.start.return_value = (None, self.run_id)
        res = self.client.post(self.root, headers=self.headers)
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.json(), {"run_id": str(self.run_id)})
        self.backend.execute.assert_called_once_with((None, self.run_id))
        self.backend.start.side_effect = Busy
        self.assertEqual(self.client.post(self.root, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.post(self.root, headers=self.headers, json={"path": "x"}).status_code, 400)
        self.backend.execute.assert_called_once()

    def test_status(self):
        path = self.root + "/" + str(self.run_id)
        now = datetime.now(timezone.utc)
        self.backend.read.return_value = ("running", "match", now, None, None, None, {
            "matching": {"products": 3, "rejected": ["private"]}, "sources": {"ema": {"sha256": "abc"}}})
        self.assertEqual(self.client.get(path, headers=self.headers).json()["status"], "running")
        response = self.client.get(path + "/report", headers=self.headers).json()
        self.assertEqual(response["matching"], {"products": 3})
        self.assertEqual(response["status"], "running")
        self.assertEqual(response["run_id"], str(self.run_id))
        self.assertEqual(self.client.get(path + "/report").status_code, 401)
        self.assertEqual(self.client.get(self.root + "/bad", headers=self.headers).status_code, 422)
        self.backend.read.side_effect = HTTPException(404, "unknown_run")
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        self.backend.read.side_effect = RuntimeError("private")
        self.assertEqual(self.client.get(path, headers=self.headers).json(), {"detail": "internal_error"})

    def test_version(self):
        self.backend.version.return_value = None
        path = "/api/v1/catalog/version"
        self.assertEqual(self.client.get(path, headers=self.headers).json()["status"], "unpublished")
        self.backend.version.return_value = ("v", datetime.now(timezone.utc))
        self.assertEqual(self.client.get(path, headers=self.headers).json()["version"], "v")

    def test_abandoned_report(self):
        path = self.root + "/" + str(self.run_id)
        now = datetime.now(timezone.utc)
        self.backend.read.return_value = ("failed", "load", now, now, None, "interrupted",
                                          {"status": "running", "result": "candidate_created"})
        for endpoint in (path, path + "/report"):
            result = self.client.get(endpoint, headers=self.headers).json()
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error"], "interrupted")
            self.assertIsNone(result.get("result"))

    def test_background_failure(self):
        from app.api import Service
        self.backend.start.return_value = (None, self.run_id)
        self.backend.execute.side_effect = Service().execute
        with patch("app.api.pipeline", side_effect=RuntimeError("private")), self.assertLogs("medhub") as logs:
            res = self.client.post(self.root, headers=self.headers)
        self.assertEqual(res.status_code, 202)
        self.assertIn("background_error", logs.output[0])
        self.assertNotIn("private", logs.output[0])
