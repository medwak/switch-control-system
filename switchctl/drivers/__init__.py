from __future__ import annotations

from ..base import SwitchDriver
from ..models import SwitchError


def make_driver(cfg: dict) -> SwitchDriver:
    """Build a driver from a config dict, e.g. {"driver": "sim", ...}."""
    kind = cfg.get("driver", "sim")
    if kind == "sim":
        from .sim import SimulatedSwitch
        return SimulatedSwitch(
            name=cfg.get("name", "sim-sw1"),
            port_count=cfg.get("ports", 24),
            poe_ports=cfg.get("poe_ports", 8),
            poe_budget_w=cfg.get("poe_budget_w", 120.0),
            state_file=cfg.get("state_file"),
        )
    if kind == "cli":
        from .cli_ssh import CliSwitch
        return CliSwitch(
            host=cfg["host"],
            username=cfg["username"],
            password=cfg.get("password", ""),
            device_type=cfg.get("device_type", "cisco_ios"),
            secret=cfg.get("secret", ""),
            port=cfg.get("ssh_port", 22),
        )
    if kind == "snmp":
        from .snmp import SnmpSwitch
        return SnmpSwitch(
            host=cfg["host"],
            community=cfg.get("community", "public"),
            write_community=cfg.get("write_community"),
            version=cfg.get("version", "2c"),
        )
    raise SwitchError(f"unknown driver: {kind!r}")
