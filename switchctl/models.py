"""Data models shared by all switch drivers."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional


@dataclass
class PortCounters:
    rx_bytes: int = 0
    tx_bytes: int = 0
    rx_packets: int = 0
    tx_packets: int = 0
    rx_errors: int = 0
    tx_errors: int = 0


@dataclass
class Port:
    index: int
    name: str
    description: str = ""
    admin_up: bool = True
    oper_up: bool = False
    speed_mbps: int = 1000
    duplex: str = "full"            # full | half | auto
    mode: str = "access"            # access | trunk
    access_vlan: int = 1
    trunk_vlans: List[int] = field(default_factory=list)
    native_vlan: int = 1
    poe_enabled: bool = False
    poe_capable: bool = False
    poe_watts: float = 0.0
    counters: PortCounters = field(default_factory=PortCounters)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Vlan:
    vid: int
    name: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MacEntry:
    mac: str
    vlan: int
    port: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SwitchInfo:
    name: str
    model: str = ""
    vendor: str = ""
    firmware: str = ""
    uptime_s: int = 0
    port_count: int = 0
    poe_budget_w: float = 0.0
    poe_used_w: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


class SwitchError(Exception):
    """Raised for any switch control failure."""


class ValidationError(SwitchError):
    """Raised when a request is invalid (bad VLAN id, unknown port, ...)."""


def valid_vlan(vid: int) -> int:
    if not isinstance(vid, int) or not 1 <= vid <= 4094:
        raise ValidationError(f"VLAN id must be 1-4094, got {vid!r}")
    return vid


def normalize_mac(mac: str) -> str:
    digits = "".join(c for c in mac.lower() if c in "0123456789abcdef")
    if len(digits) != 12:
        raise ValidationError(f"invalid MAC address: {mac!r}")
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def parse_vlan_list(spec: str) -> List[int]:
    """Parse '10,20,30-35' into a sorted list of VLAN ids."""
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a), int(b)
            if lo > hi:
                raise ValidationError(f"bad VLAN range: {part}")
            out.update(range(valid_vlan(lo), valid_vlan(hi) + 1))
        else:
            out.add(valid_vlan(int(part)))
    return sorted(out)
