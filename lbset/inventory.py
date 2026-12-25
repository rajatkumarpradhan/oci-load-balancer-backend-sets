"""Read a load balancer inventory and refuse anything it cannot trust."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

PROTOCOLS = ("HTTP", "HTTPS", "TCP")
POLICIES = ("ROUND_ROBIN", "LEAST_CONNECTIONS", "IP_HASH", "WEIGHTED_ROUND_ROBIN")


class InventoryError(ValueError):
    """Raised when the inventory cannot be read as a load balancer."""


@dataclass(frozen=True)
class Backend:
    ip: str
    port: int
    weight: int = 1
    backup: bool = False

    @property
    def address(self) -> str:
        return f"{self.ip}:{self.port}"


@dataclass(frozen=True)
class HealthChecker:
    protocol: str
    port: int
    interval_ms: int
    timeout_ms: int
    retries: int
    url_path: str = "/"


@dataclass(frozen=True)
class BackendSet:
    name: str
    policy: str
    health_checker: HealthChecker
    backends: tuple[Backend, ...]
    session_persistence: bool = False


@dataclass(frozen=True)
class Listener:
    name: str
    port: int
    protocol: str
    backend_set: str
    ssl: bool = False


@dataclass(frozen=True)
class Inventory:
    name: str
    shape: str
    backend_sets: tuple[BackendSet, ...]
    listeners: tuple[Listener, ...]

    def backend_set(self, name: str) -> BackendSet | None:
        for item in self.backend_sets:
            if item.name == name:
                return item
        return None


def _require(payload: dict, key: str, where: str):
    if key not in payload:
        raise InventoryError(f"{where} is missing {key}")
    return payload[key]


def _port(value, where: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise InventoryError(f"{where} has a port that is not a number") from exc
    if port < 1 or port > 65535:
        raise InventoryError(f"{where} has a port outside 1 to 65535")
    return port


def _health_checker(payload: dict, where: str) -> HealthChecker:
    protocol = str(_require(payload, "protocol", where)).upper()
    if protocol not in PROTOCOLS:
        raise InventoryError(f"{where} has an unknown health check protocol {protocol!r}")
    interval = int(_require(payload, "interval_ms", where))
    timeout = int(_require(payload, "timeout_ms", where))
    retries = int(_require(payload, "retries", where))
    if interval <= 0 or timeout <= 0:
        raise InventoryError(f"{where} has a non-positive interval or timeout")
    if retries < 1:
        raise InventoryError(f"{where} needs at least one retry")
    return HealthChecker(
        protocol=protocol,
        port=_port(_require(payload, "port", where), where),
        interval_ms=interval,
        timeout_ms=timeout,
        retries=retries,
        url_path=str(payload.get("url_path", "/")),
    )


def _backends(payload, where: str) -> tuple[Backend, ...]:
    if not isinstance(payload, list):
        raise InventoryError(f"{where} has backends that are not a list")
    backends: list[Backend] = []
    for position, entry in enumerate(payload, start=1):
        if not isinstance(entry, dict):
            raise InventoryError(f"{where} backend {position} is not an object")
        ip = str(_require(entry, "ip", f"{where} backend {position}")).strip()
        if not ip:
            raise InventoryError(f"{where} backend {position} has no address")
        weight = int(entry.get("weight", 1))
        if weight < 0 or weight > 100:
            raise InventoryError(f"{where} backend {ip} has a weight outside 0 to 100")
        backends.append(
            Backend(
                ip=ip,
                port=_port(_require(entry, "port", f"{where} backend {ip}"), f"{where} backend {ip}"),
                weight=weight,
                backup=bool(entry.get("backup", False)),
            )
        )
    return tuple(backends)


def load_inventory(path: str | Path) -> Inventory:
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise InventoryError("the inventory must be a JSON object")
    name = str(_require(payload, "name", "the load balancer"))
    shape = str(_require(payload, "shape", "the load balancer"))
    raw_sets = _require(payload, "backend_sets", "the load balancer")
    if not isinstance(raw_sets, list) or not raw_sets:
        raise InventoryError("the load balancer has no backend sets")
    sets: list[BackendSet] = []
    seen: set[str] = set()
    for entry in raw_sets:
        if not isinstance(entry, dict):
            raise InventoryError("a backend set is not an object")
        set_name = str(_require(entry, "name", "a backend set"))
        if set_name in seen:
            raise InventoryError(f"backend set {set_name} appears twice")
        seen.add(set_name)
        policy = str(_require(entry, "policy", f"backend set {set_name}")).upper()
        if policy not in POLICIES:
            raise InventoryError(f"backend set {set_name} has an unknown policy {policy!r}")
        sets.append(
            BackendSet(
                name=set_name,
                policy=policy,
                health_checker=_health_checker(
                    _require(entry, "health_checker", f"backend set {set_name}"),
                    f"backend set {set_name}",
                ),
                backends=_backends(entry.get("backends", []), f"backend set {set_name}"),
                session_persistence=bool(entry.get("session_persistence", False)),
            )
        )
    listeners: list[Listener] = []
    for entry in payload.get("listeners", []) or []:
        if not isinstance(entry, dict):
            raise InventoryError("a listener is not an object")
        listener_name = str(_require(entry, "name", "a listener"))
        protocol = str(_require(entry, "protocol", f"listener {listener_name}")).upper()
        if protocol not in PROTOCOLS:
            raise InventoryError(f"listener {listener_name} has an unknown protocol {protocol!r}")
        target = str(_require(entry, "backend_set", f"listener {listener_name}"))
        if target not in seen:
            raise InventoryError(f"listener {listener_name} points at unknown backend set {target}")
        listeners.append(
            Listener(
                name=listener_name,
                port=_port(_require(entry, "port", f"listener {listener_name}"), f"listener {listener_name}"),
                protocol=protocol,
                backend_set=target,
                ssl=bool(entry.get("ssl", False)),
            )
        )
    return Inventory(name=name, shape=shape, backend_sets=tuple(sets), listeners=tuple(listeners))
