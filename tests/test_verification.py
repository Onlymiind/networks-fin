import contextlib
import unittest
from unittest.mock import patch

from scripts import verify_live


class VerificationTests(unittest.TestCase):
    def test_missing_node_fails(self):
        with patch.object(verify_live, "resource", return_value={"items": []}):
            with self.assertRaisesRegex(RuntimeError, "Three nodes"):
                verify_live.k3s()

    def test_not_ready_node_fails(self):
        nodes = [
            {
                "metadata": {"name": name},
                "status": {
                    "conditions": [
                        {"type": "Ready", "status": "False" if name == "worker1" else "True"}
                    ]
                },
            }
            for name in ["control", "worker1", "worker2"]
        ]
        with patch.object(verify_live, "resource", return_value={"items": nodes}):
            with self.assertRaisesRegex(RuntimeError, "worker1"):
                verify_live.k3s()

    def test_absent_scrape_targets_fail(self):
        with (
            patch.object(
                verify_live, "forwarded", return_value=contextlib.nullcontext("http://test")
            ),
            patch.object(verify_live, "get_json", return_value={"data": {"activeTargets": []}}),
        ):
            with self.assertRaisesRegex(RuntimeError, "scrape targets"):
                verify_live.telemetry()

    def test_alert_must_match_node_and_be_active(self):
        alert = {
            "labels": {"alertname": "LabNodeNotReady", "node": "worker2"},
            "status": {"state": "active"},
        }
        with (
            patch.object(
                verify_live,
                "forwarded",
                side_effect=lambda *a: contextlib.nullcontext("http://test"),
            ),
            patch.object(verify_live, "get_json", return_value=[alert]),
        ):
            self.assertFalse(verify_live.alert_received("LabNodeNotReady", "worker1"))
            self.assertTrue(verify_live.alert_received("LabNodeNotReady", "worker2"))
            alert["status"]["state"] = "suppressed"
            self.assertFalse(verify_live.alert_received("LabNodeNotReady", "worker2"))


if __name__ == "__main__":
    unittest.main()
