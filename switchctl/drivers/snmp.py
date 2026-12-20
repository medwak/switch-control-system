"""SNMP driver using the net-snmp command line tools (snmpwalk / snmpget / snmpset).

Covers the standard IF-MIB: port inventory, admin/oper status, description
(ifAlias), speed and counters. Needs a write community for set operations.
VLAN, PoE and MAC-table control are vendor/CLI specific, so use the "cli"
driver for those.

Install: apt install snmp   (provides snmpwalk, snmpget, snmpset)
"""
from __future__ import annotations

import re
import subprocess
from typing import Dict, List, Optional

from ..base import SwitchDriver
from ..models import (MacEntry, Port, PortCounters, SwitchError, SwitchInfo,
                      ValidationError, Vlan)

OID_SYSNAME = "1.3.6.1.2.1.1.5.0"
OID_SYSDESCR = "1.3.6.1.2.1.1.1.0"
OID_UPTIME = "1.3.6.1.2.1.1.3.0"
OID_IFDESCR = "1.3.6.1.2.1.2.2.1.2"
OID_ADMIN = "1.3.6.1.2.1.2.2.1.7"
OID_OPER = "1.3.6.1.2.1.2.2.1.8"
OID_IFALIAS = "1.3.6.1.2.1.31.1.1.1.18"
OID_HIGHSPEED = "1.3.6.1.2.1.31.1.1.1.15"
OID_HC_IN = "1.3.6.1.2.1.31.1.1.1.6"
OID_HC_OUT = "1.3.6.1.2.1.31.1.1.1.10"
OID_IN_ERR = "1.3.6.1.2.1.2.2.1.14"
OID_OUT_ERR = "1.3.6.1.2.1.2.2.1.20"


class SnmpSwitch(SwitchDriver):
    def __init__(self, host: str, community: str = "public",
                 write_community: Optional[str] = None, version: str = "2c",
                 timeout: int = 5):
        if version not in ("1", "2c"):
            raise SwitchError("only SNMP v1/v2c supported by this driver")
        self.host, self.community = host, community
        self.write_community = write_community
        self.version, self.timeout = version, timeout

    # ---- plumbing ---------------------------------------------------
    def _run(self, tool: str, community: str, args: List[str]) -> str:
        cmd = [tool, f"-v{self.version}", "-c", community, "-On", "-Oq",
               "-t", str(self.timeout), "-r", "1", self.host] + args
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=self.timeout * 4 + 5)
        except FileNotFoundError as e:
            raise SwitchError(f"{tool} not found; install net-snmp tools") from e
        except subprocess.TimeoutExpired as e:
            raise SwitchError(f"SNMP timeout talking to {self.host}") from e
        if r.returncode != 0:
            raise SwitchError(f"{tool} failed: {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout

    def _walk(self, oid: str) -> Dict[int, str]:
        out: Dict[int, str] = {}
        for line in self._run("snmpwalk", self.community, [oid]).splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                continue
            try:
                idx = int(parts[0].rsplit(".", 1)[1])
            except (ValueError, IndexError):
                continue
            out[idx] = parts[1].strip().strip('"')
        return out

    def _get(self, oid: str) -> str:
        line = self._run("snmpget", self.community, [oid]).strip()
        parts = line.split(None, 1)
        return parts[1].strip().strip('"') if len(parts) == 2 else ""

    def _set(self, oid: str, typ: str, value: str) -> None:
        if not self.write_community:
            raise SwitchError("write_community is required for SNMP set")
        self._run("snmpset", self.write_community, [oid, typ, value])

    def _ifindex(self, name: str) -> int:
        for idx, descr in self._walk(OID_IFDESCR).items():
            if descr.lower() == name.lower():
                return idx
        raise ValidationError(f"unknown port: {name}")

    # ---- inspection -------------------------------------------------
    def info(self) -> SwitchInfo:
        up = re.search(r"\d+", self._get(OID_UPTIME))
        descr = self._get(OID_SYSDESCR)
        return SwitchInfo(
            name=self._get(OID_SYSNAME), model=descr[:60], vendor="snmp",
            uptime_s=int(up.group(0)) // 100 if up else 0,
            port_count=len(self._walk(OID_IFDESCR)),
        )

    def ports(self) -> List[Port]:
        descr = self._walk(OID_IFDESCR)
        admin = self._walk(OID_ADMIN)
        oper = self._walk(OID_OPER)
        alias = self._walk(OID_IFALIAS)
        speed = self._walk(OID_HIGHSPEED)
        rx, tx = self._walk(OID_HC_IN), self._walk(OID_HC_OUT)
        rxe, txe = self._walk(OID_IN_ERR), self._walk(OID_OUT_ERR)

        def num(d: Dict[int, str], i: int) -> int:
            m = re.search(r"\d+", d.get(i, "0"))
            return int(m.group(0)) if m else 0

        ports = []
        for idx, name in sorted(descr.items()):
            ports.append(Port(
                index=idx, name=name, description=alias.get(idx, ""),
                admin_up=admin.get(idx, "").startswith("1") or "up" in admin.get(idx, ""),
                oper_up=oper.get(idx, "").startswith("1") or "up" in oper.get(idx, ""),
                speed_mbps=num(speed, idx),
                counters=PortCounters(rx_bytes=num(rx, idx), tx_bytes=num(tx, idx),
                                      rx_errors=num(rxe, idx), tx_errors=num(txe, idx)),
            ))
        return ports

    def port(self, name: str) -> Port:
        for p in self.ports():
            if p.name.lower() == name.lower():
                return p
        raise ValidationError(f"unknown port: {name}")

    def vlans(self) -> List[Vlan]:
        raise NotImplementedError("use the 'cli' driver for VLAN operations")

    def mac_table(self) -> List[MacEntry]:
        raise NotImplementedError("use the 'cli' driver for the MAC table")

    # ---- control ----------------------------------------------------
    def set_port_admin(self, name: str, up: bool) -> None:
        self._set(f"{OID_ADMIN}.{self._ifindex(name)}", "i", "1" if up else "2")

    def set_port_description(self, name: str, text: str) -> None:
        if "\n" in text:
            raise ValidationError("newlines not allowed")
        self._set(f"{OID_IFALIAS}.{self._ifindex(name)}", "s", text)

    def set_port_speed(self, name, speed_mbps, duplex="full"):
        raise NotImplementedError("speed/duplex is vendor specific; use 'cli' driver")

    def set_poe(self, name, enabled):
        raise NotImplementedError("PoE control is vendor specific; use 'cli' driver")

    def create_vlan(self, vid, name=""):
        raise NotImplementedError("use the 'cli' driver for VLAN operations")

    def delete_vlan(self, vid):
        raise NotImplementedError("use the 'cli' driver for VLAN operations")

    def set_access_vlan(self, name, vid):
        raise NotImplementedError("use the 'cli' driver for VLAN operations")

    def set_trunk(self, name, allowed, native=1):
        raise NotImplementedError("use the 'cli' driver for VLAN operations")

    def save_config(self) -> None:
        raise NotImplementedError("config save is vendor specific; use 'cli' driver")
