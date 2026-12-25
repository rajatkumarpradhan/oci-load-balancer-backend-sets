import json
import os
import tempfile
import unittest
from pathlib import Path

from lbset.cli import EXIT_CLEAN, EXIT_FINDINGS, EXIT_INPUT_ERROR, main
from lbset.inventory import Backend, BackendSet, HealthChecker, Inventory, Listener
from lbset.rules import Policy, lint

HERE = Path(__file__).resolve().parent.parent


def checker(protocol="HTTP", port=8080, interval=5000, timeout=2000, retries=2):
    return HealthChecker(protocol=protocol, port=port, interval_ms=interval, timeout_ms=timeout, retries=retries)


def backend_set(name="web", backends=None, health=None, policy="ROUND_ROBIN", persistence=False):
    if backends is None:
        backends = (Backend("10.0.0.1", 8080), Backend("10.0.0.2", 8080))
    return BackendSet(
        name=name,
        policy=policy,
        health_checker=health or checker(),
        backends=tuple(backends),
        session_persistence=persistence,
    )


def inventory(sets=None, listeners=None):
    return Inventory(
        name="lb",
        shape="flexible",
        backend_sets=tuple(sets if sets is not None else [backend_set()]),
        listeners=tuple(
            listeners
            if listeners is not None
            else [Listener("https", 443, "HTTPS", "web", ssl=True)]
        ),
    )


def codes(report):
    return sorted({finding.code for finding in report.findings})


class CleanTests(unittest.TestCase):
    def test_a_healthy_load_balancer_has_no_findings(self):
        report = lint(inventory())
        self.assertEqual(report.findings, ())
        self.assertEqual(report.backend_sets, 1)
        self.assertEqual(report.listeners, 1)


class BackendRuleTests(unittest.TestCase):
    def test_lb001_when_the_set_has_no_backends(self):
        report = lint(inventory(sets=[backend_set(backends=())]))
        self.assertIn("LB001", codes(report))

    def test_lb001_when_every_backend_is_a_backup(self):
        report = lint(inventory(sets=[backend_set(backends=(Backend("10.0.0.1", 8080, backup=True),))]))
        self.assertIn("LB001", codes(report))

    def test_lb002_with_a_single_usable_backend(self):
        report = lint(inventory(sets=[backend_set(backends=(Backend("10.0.0.1", 8080),))]))
        self.assertIn("LB002", codes(report))

    def test_lb003_for_a_drained_backend(self):
        report = lint(inventory(sets=[backend_set(backends=(
            Backend("10.0.0.1", 8080),
            Backend("10.0.0.2", 8080),
            Backend("10.0.0.3", 8080, weight=0),
        ))]))
        self.assertIn("LB003", codes(report))

    def test_lb009_when_every_backend_is_backup(self):
        report = lint(inventory(sets=[backend_set(backends=(
            Backend("10.0.0.1", 8080, backup=True),
            Backend("10.0.0.2", 8080, backup=True),
        ))]))
        self.assertIn("LB009", codes(report))


class HealthRuleTests(unittest.TestCase):
    def test_lb004_for_a_slow_interval(self):
        report = lint(inventory(sets=[backend_set(health=checker(interval=30000, timeout=3000))]))
        self.assertIn("LB004", codes(report))

    def test_lb005_when_the_timeout_equals_the_interval(self):
        report = lint(inventory(sets=[backend_set(health=checker(interval=5000, timeout=5000))]))
        self.assertIn("LB005", codes(report))

    def test_lb006_for_too_many_retries(self):
        report = lint(inventory(sets=[backend_set(health=checker(retries=4))]))
        self.assertIn("LB006", codes(report))

    def test_lb007_for_a_tcp_check_on_an_https_backend(self):
        report = lint(inventory(sets=[backend_set(
            backends=(Backend("10.0.0.1", 443), Backend("10.0.0.2", 443)),
            health=checker(protocol="TCP", port=443),
        )]))
        self.assertIn("LB007", codes(report))

    def test_a_tcp_check_on_a_plain_port_is_fine(self):
        report = lint(inventory(sets=[backend_set(
            backends=(Backend("10.0.0.1", 8080), Backend("10.0.0.2", 8080)),
            health=checker(protocol="TCP", port=8080),
        )]))
        self.assertNotIn("LB007", codes(report))


class ListenerRuleTests(unittest.TestCase):
    def test_lb008_for_a_plain_listener(self):
        report = lint(inventory(listeners=[Listener("http", 80, "HTTP", "web", ssl=False)]))
        self.assertIn("LB008", codes(report))

    def test_a_policy_can_allow_plain_listeners(self):
        report = lint(
            inventory(listeners=[Listener("http", 80, "HTTP", "web", ssl=False)]),
            Policy(require_tls_on_listeners=False),
        )
        self.assertNotIn("LB008", codes(report))


class DuplicateTests(unittest.TestCase):
    def test_lb010_when_one_address_sits_in_two_sets(self):
        shared = Backend("10.0.0.9", 8080)
        report = lint(inventory(sets=[
            backend_set(name="a", backends=(shared, Backend("10.0.0.1", 8080))),
            backend_set(name="b", backends=(shared, Backend("10.0.0.2", 8080))),
        ], listeners=[Listener("https", 443, "HTTPS", "a", ssl=True)]))
        self.assertIn("LB010", codes(report))

    def test_the_same_address_twice_in_one_set_is_not_a_duplicate(self):
        shared = Backend("10.0.0.9", 8080)
        report = lint(inventory(sets=[backend_set(backends=(shared, shared))]))
        self.assertNotIn("LB010", codes(report))


class PolicyTests(unittest.TestCase):
    def test_the_default_policy_is_strict_about_tls(self):
        self.assertTrue(Policy().require_tls_on_listeners)
        self.assertEqual(Policy().max_health_interval_ms, 10000)

    def test_a_policy_file_is_read(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"max_health_interval_ms": 20000, "min_retries": 3, "require_tls_on_listeners": False}, handle)
        handle.close()
        try:
            policy = Policy.from_file(handle.name)
        finally:
            os.unlink(handle.name)
        self.assertEqual(policy.max_health_interval_ms, 20000)
        self.assertEqual(policy.min_retries, 3)
        self.assertFalse(policy.require_tls_on_listeners)

    def test_a_non_positive_interval_is_refused(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"max_health_interval_ms": 0}, handle)
        handle.close()
        try:
            with self.assertRaises(ValueError):
                Policy.from_file(handle.name)
        finally:
            os.unlink(handle.name)

    def test_no_policy_file_means_the_default(self):
        self.assertEqual(Policy.from_file(None).max_health_interval_ms, 10000)


class ReportTests(unittest.TestCase):
    def test_findings_are_sorted_by_severity(self):
        report = lint(inventory(sets=[backend_set(backends=(
            Backend("10.0.0.1", 8080),
            Backend("10.0.0.2", 8080, weight=0),
        ))]))
        # LB002 (medium) sorts before LB003 (low), so the worst finding leads.
        self.assertEqual([finding.code for finding in report.findings], ["LB002", "LB003"])

    def test_counts_and_filtering(self):
        report = lint(inventory(sets=[backend_set(backends=())]))
        self.assertEqual(report.counts["high"], 1)
        self.assertEqual(len(report.at_or_above("high")), 1)

    def test_the_report_serialises(self):
        payload = lint(inventory(sets=[backend_set(backends=())])).as_dict()
        self.assertEqual(payload["backend_sets"], 1)
        self.assertEqual(payload["findings"][0]["code"], "LB001")


class CliTests(unittest.TestCase):
    def test_the_sample_inventory_reports_findings(self):
        code = main([str(HERE / "samples" / "inventory.json"), "--policy", str(HERE / "samples" / "policy.json"), "--fail-on", "high"])
        self.assertEqual(code, EXIT_FINDINGS)

    def test_json_output_is_clean(self):
        self.assertEqual(main([str(HERE / "samples" / "inventory.json"), "--json"]), EXIT_CLEAN)

    def test_a_missing_inventory_is_an_input_error(self):
        self.assertEqual(main([str(HERE / "samples" / "nope.json")]), EXIT_INPUT_ERROR)


if __name__ == "__main__":
    unittest.main()
