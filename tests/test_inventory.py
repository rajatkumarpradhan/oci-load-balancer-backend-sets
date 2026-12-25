import json
import os
import tempfile
import unittest
from pathlib import Path

from lbset.inventory import InventoryError, load_inventory

HERE = Path(__file__).resolve().parent.parent


def write(payload):
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(payload, handle)
    handle.close()
    return handle.name


def base():
    return {
        "name": "lb",
        "shape": "flexible",
        "backend_sets": [
            {
                "name": "web",
                "policy": "ROUND_ROBIN",
                "health_checker": {"protocol": "HTTP", "port": 8080, "interval_ms": 5000, "timeout_ms": 2000, "retries": 2},
                "backends": [{"ip": "10.0.0.1", "port": 8080}],
            }
        ],
        "listeners": [{"name": "https", "port": 443, "protocol": "HTTPS", "backend_set": "web", "ssl": True}],
    }


class LoadTests(unittest.TestCase):
    def test_reads_the_sample(self):
        inventory = load_inventory(HERE / "samples" / "inventory.json")
        self.assertEqual(len(inventory.backend_sets), 3)
        self.assertEqual(len(inventory.listeners), 3)
        self.assertEqual(inventory.backend_set("web-primary").backends[0].ip, "10.0.10.11")

    def test_defaults_fill_in(self):
        inventory = load_inventory(write(base()))
        backend = inventory.backend_sets[0].backends[0]
        self.assertEqual(backend.weight, 1)
        self.assertFalse(backend.backup)
        self.assertEqual(inventory.backend_sets[0].health_checker.url_path, "/")

    def test_policy_and_protocol_are_upper_cased(self):
        payload = base()
        payload["backend_sets"][0]["policy"] = "round_robin"
        payload["backend_sets"][0]["health_checker"]["protocol"] = "http"
        inventory = load_inventory(write(payload))
        self.assertEqual(inventory.backend_sets[0].policy, "ROUND_ROBIN")
        self.assertEqual(inventory.backend_sets[0].health_checker.protocol, "HTTP")

    def test_a_missing_key_is_refused(self):
        payload = base()
        del payload["shape"]
        with self.assertRaisesRegex(InventoryError, "missing shape"):
            load_inventory(write(payload))

    def test_a_load_balancer_with_no_backend_sets_is_refused(self):
        payload = base()
        payload["backend_sets"] = []
        with self.assertRaisesRegex(InventoryError, "no backend sets"):
            load_inventory(write(payload))

    def test_a_duplicate_backend_set_name_is_refused(self):
        payload = base()
        payload["backend_sets"].append(dict(payload["backend_sets"][0]))
        with self.assertRaisesRegex(InventoryError, "appears twice"):
            load_inventory(write(payload))

    def test_an_unknown_policy_is_refused(self):
        payload = base()
        payload["backend_sets"][0]["policy"] = "MAGIC"
        with self.assertRaisesRegex(InventoryError, "unknown policy"):
            load_inventory(write(payload))

    def test_a_port_outside_the_range_is_refused(self):
        payload = base()
        payload["backend_sets"][0]["backends"][0]["port"] = 70000
        with self.assertRaisesRegex(InventoryError, "outside 1 to 65535"):
            load_inventory(write(payload))

    def test_a_negative_weight_is_refused(self):
        payload = base()
        payload["backend_sets"][0]["backends"][0]["weight"] = -5
        with self.assertRaisesRegex(InventoryError, "weight outside 0 to 100"):
            load_inventory(write(payload))

    def test_a_listener_on_an_unknown_backend_set_is_refused(self):
        payload = base()
        payload["listeners"][0]["backend_set"] = "ghost"
        with self.assertRaisesRegex(InventoryError, "unknown backend set"):
            load_inventory(write(payload))

    def test_a_non_positive_health_interval_is_refused(self):
        payload = base()
        payload["backend_sets"][0]["health_checker"]["interval_ms"] = 0
        with self.assertRaisesRegex(InventoryError, "non-positive"):
            load_inventory(write(payload))

    def test_zero_retries_is_refused(self):
        payload = base()
        payload["backend_sets"][0]["health_checker"]["retries"] = 0
        with self.assertRaisesRegex(InventoryError, "at least one retry"):
            load_inventory(write(payload))

    def test_an_unknown_health_protocol_is_refused(self):
        payload = base()
        payload["backend_sets"][0]["health_checker"]["protocol"] = "UDP"
        with self.assertRaisesRegex(InventoryError, "unknown health check protocol"):
            load_inventory(write(payload))

    def test_a_missing_file_is_an_oserror(self):
        with self.assertRaises(OSError):
            load_inventory("/tmp/definitely-not-here.json")


if __name__ == "__main__":
    unittest.main()
