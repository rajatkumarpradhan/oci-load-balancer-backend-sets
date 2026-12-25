"""Rules for a load balancer inventory, and the policy that tunes them."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .inventory import BackendSet, Inventory

SEVERITIES = ("low", "medium", "high")
_RANK = {name: position for position, name in enumerate(SEVERITIES)}

RULES: dict[str, tuple[str, str]] = {
    "LB001": ("backend set has no backends", "high"),
    "LB002": ("only one usable backend", "medium"),
    "LB003": ("backend is drained with weight zero", "low"),
    "LB004": ("health check interval is slower than the policy allows", "medium"),
    "LB005": ("health check timeout is not shorter than the interval", "high"),
    "LB006": ("health check needs more than two retries to give up", "low"),
    "LB007": ("health check protocol does not match the backend port", "medium"),
    "LB008": ("listener has no TLS", "high"),
    "LB009": ("every backend in the set is a backup", "high"),
    "LB010": ("the same backend address appears in two sets", "low"),
}


@dataclass(frozen=True)
class Policy:
    """What this team considers a healthy load balancer."""

    max_health_interval_ms: int = 10000
    min_retries: int = 2
    require_tls_on_listeners: bool = True
    https_ports: tuple[int, ...] = (443, 8443)

    @classmethod
    def from_file(cls, path: str | Path | None) -> "Policy":
        if not path:
            return cls()
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError("the policy must be a JSON object")
        interval = int(payload.get("max_health_interval_ms", 10000))
        retries = int(payload.get("min_retries", 2))
        if interval <= 0:
            raise ValueError("max_health_interval_ms must be positive")
        if retries < 1:
            raise ValueError("min_retries must be at least one")
        return cls(
            max_health_interval_ms=interval,
            min_retries=retries,
            require_tls_on_listeners=bool(payload.get("require_tls_on_listeners", True)),
            https_ports=tuple(int(port) for port in payload.get("https_ports", [443, 8443])),
        )


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    subject: str
    message: str

    def as_row(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "subject": self.subject,
            "message": self.message,
        }


@dataclass(frozen=True)
class Report:
    inventory: str
    backend_sets: int
    listeners: int
    findings: tuple[Finding, ...]

    @property
    def counts(self) -> dict[str, int]:
        counts = {name: 0 for name in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] += 1
        return counts

    def at_or_above(self, severity: str) -> list[Finding]:
        floor = _RANK[severity]
        return [item for item in self.findings if _RANK[item.severity] >= floor]

    def by_set(self) -> dict[str, list[Finding]]:
        grouped: dict[str, list[Finding]] = {}
        for finding in self.findings:
            grouped.setdefault(finding.subject, []).append(finding)
        return grouped

    def as_dict(self) -> dict:
        return {
            "inventory": self.inventory,
            "backend_sets": self.backend_sets,
            "listeners": self.listeners,
            "counts": self.counts,
            "findings": [finding.as_row() for finding in self.findings],
        }


def _finding(code: str, subject: str, message: str) -> Finding:
    return Finding(code=code, severity=RULES[code][1], subject=subject, message=message)


def _usable(backend_set: BackendSet) -> list:
    return [backend for backend in backend_set.backends if not backend.backup and backend.weight > 0]


def _check_set(backend_set: BackendSet, policy: Policy) -> list[Finding]:
    findings: list[Finding] = []
    name = backend_set.name
    usable = _usable(backend_set)

    if not backend_set.backends:
        findings.append(_finding("LB001", name, "the set has no backends at all"))
    elif not usable:
        findings.append(_finding("LB001", name, "every backend is a backup or drained, so no traffic lands"))
    elif len(usable) == 1:
        findings.append(
            _finding("LB002", name, f"only {usable[0].address} can take traffic, so one failure is an outage")
        )

    for backend in backend_set.backends:
        if backend.weight == 0 and not backend.backup:
            findings.append(
                _finding("LB003", name, f"{backend.address} has weight zero, which drains it")
            )

    if backend_set.backends and all(backend.backup for backend in backend_set.backends):
        findings.append(_finding("LB009", name, "every backend is marked backup"))

    checker = backend_set.health_checker
    if checker.interval_ms > policy.max_health_interval_ms:
        findings.append(
            _finding(
                "LB004",
                name,
                f"the health check runs every {checker.interval_ms} ms, slower than the "
                f"{policy.max_health_interval_ms} ms the policy allows",
            )
        )
    if checker.timeout_ms >= checker.interval_ms:
        findings.append(
            _finding(
                "LB005",
                name,
                f"the health check timeout of {checker.timeout_ms} ms is not shorter than its "
                f"{checker.interval_ms} ms interval, so checks overlap",
            )
        )
    if checker.retries > policy.min_retries:
        findings.append(
            _finding(
                "LB006",
                name,
                f"a failing backend is retried {checker.retries} times before it is taken out",
            )
        )
    if checker.protocol == "TCP" and any(backend.port in policy.https_ports for backend in backend_set.backends):
        findings.append(
            _finding(
                "LB007",
                name,
                "a TCP health check cannot see an HTTPS backend that answers TCP and fails the request",
            )
        )
    return findings


def lint(inventory: Inventory, policy: Policy | None = None) -> Report:
    """Apply every rule to every backend set and listener."""

    policy = policy or Policy()
    findings: list[Finding] = []
    for backend_set in inventory.backend_sets:
        findings.extend(_check_set(backend_set, policy))

    for listener in inventory.listeners:
        if policy.require_tls_on_listeners and not listener.ssl:
            findings.append(
                _finding(
                    "LB008",
                    listener.backend_set,
                    f"listener {listener.name} on port {listener.port} is plain {listener.protocol}",
                )
            )

    seen: dict[str, str] = {}
    for backend_set in inventory.backend_sets:
        for backend in backend_set.backends:
            if backend.address in seen and seen[backend.address] != backend_set.name:
                findings.append(
                    _finding(
                        "LB010",
                        backend_set.name,
                        f"{backend.address} also sits in {seen[backend.address]}",
                    )
                )
            seen.setdefault(backend.address, backend_set.name)

    findings.sort(key=lambda finding: (-_RANK[finding.severity], finding.subject, finding.code))
    return Report(
        inventory=inventory.name,
        backend_sets=len(inventory.backend_sets),
        listeners=len(inventory.listeners),
        findings=tuple(findings),
    )
