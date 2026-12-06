import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

from app.main import create_app


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    def test_liveness_does_not_need_database(self):
        with patch("app.main.connect", side_effect=AssertionError("Must not connect")):
            self.assertEqual(self.client.get("/healthz").status_code, 200)

    def test_invalid_input(self):
        for payload in ({}, {"text": " "}, {"text": "x" * 501}, {"text": 12}, []):
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.client.put(f"/api/notes/{uuid4()}", json=payload).status_code, 400
                )

    def test_database_error_is_retryable_and_redacted(self):
        with patch("app.main.connect", side_effect=psycopg.OperationalError("secret-password")):
            response = self.client.get("/api/notes")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"secret-password", response.data)

    def test_metrics_use_bounded_route_labels(self):
        self.client.get(f"/api/notes/{uuid4()}/missing")
        response = self.client.get("/metrics")
        self.assertIn(b'route="unmatched"', response.data)


@unittest.skipUnless(os.environ.get("DATABASE_URL"), "DATABASE_URL required for PostgreSQL tests")
class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS notes (id uuid PRIMARY KEY, body text NOT NULL "
                "CHECK (length(body) BETWEEN 1 AND 500), "
                "created_at timestamptz NOT NULL DEFAULT now())"
            )

    def setUp(self):
        self.client = create_app().test_client()

    def test_write_retry_conflict_and_read_from_second_instance(self):
        note_id = str(uuid4())
        path = f"/api/notes/{note_id}"
        payload = {"text": "Запись ' OR 1=1; <script>alert(1)</script>"}
        self.assertEqual(self.client.put(path, json=payload).status_code, 201)
        self.assertEqual(self.client.put(path, json=payload).status_code, 200)
        self.assertEqual(self.client.put(path, json={"text": "different"}).status_code, 409)
        other_instance = create_app().test_client()
        self.assertEqual(other_instance.get(path).json["text"], payload["text"])
        self.assertEqual(other_instance.get("/readyz").status_code, 200)

    def test_unknown_note(self):
        self.assertEqual(self.client.get(f"/api/notes/{uuid4()}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
