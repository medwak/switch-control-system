"""In-memory simulated switch for development, demos and tests."""
from __future__ import annotations

import json
import random
import time
from dataclasses import asdict
from typing import Dict, List, Optional

from ..base import SwitchDriver
from ..models import (MacEntry, Port, PortCounters, SwitchError, SwitchInfo,
                      ValidationError, Vlan, normalize_mac, valid_vlan)

VALID_SPEEDS = (10, 100, 1000, 2500, 10000)
POE_WATTS_PER_PORT = 7.5


class SimulatedSwitch(SwitchDriver):
    def __init__(self, name: str = "sim-sw1", port_count: int = 24,
                 poe_ports: int = 8, poe_budget_w: float = 120.0,
                 state_file: Optional[str] = None):
        self.name = name
        self.state_file = state_file
        self.poe_budget_w = poe_budget_w
        self._boot = time.time()
        self._ports: Dict[str, Port] = {}
        self._vlans: Dict[int, Vlan] = {1: Vlan(1, "default")}
        self._macs: List[MacEntry] = []
        for i in range(1, port_count + 1):
            pname = f"Gi1/0/{i}"
            self._ports[pname] = Port(
                index=i, name=pname, oper_up=False,
                poe_capable=i <= poe_ports,
            )
        if not self._load():
            self._seed()

    # ---- helpers ----------------------------------------------------
    def _get(self, name: str) -> Port:
        p = self._ports.get(name)
        if p is None:
            raise ValidationError(f"unknown port: {name}")
        return p

    def _refresh_oper(self, p: Port) -> None:
        # a port is operationally up only if admin up and a device is "plugged in"
        p.oper_up = p.admin_up and any(m.port == p.name for m in self._macs)

    def _poe_used(self) -> float:
        return sum(p.poe_watts for p in self._ports.values())

    def _seed(self) -> None:
        """A few connected devices so the simulator is not empty."""
        for pname, mac, vid in (("Gi1/0/1", "aa:bb:cc:00:00:01", 1),
                                ("Gi1/0/2", "aa:bb:cc:00:00:02", 1),
                                ("Gi1/0/3", "aa:bb:cc:00:00:03", 1)):
            self._macs.append(MacEntry(mac, vid, pname))
        for p in self._ports.values():
            self._refresh_oper(p)

    # ---- persistence ------------------------------------------------
    def _load(self) -> bool:
        if not self.state_file:
            return False
        try:
            with open(self.state_file) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return False
        for pd in raw.get("ports", []):
            pd["counters"] = PortCounters(**pd["counters"])
            p = Port(**pd)
            self._ports[p.name] = p
        self._vlans = {v["vid"]: Vlan(**v) for v in raw.get("vlans", [])}
        self._macs = [MacEntry(**m) for m in raw.get("macs", [])]
        return True

    def save_config(self) -> None:
        if not self.state_file:
            return
        data = {
            "ports": [asdict(p) for p in self._ports.values()],
            "vlans": [asdict(v) for v in self._vlans.values()],
            "macs": [asdict(m) for m in self._macs],
        }
        with open(self.state_file, "w") as f:
            json.dump(data, f, indent=2)

    # ---- inspection -------------------------------------------------
    def info(self) -> SwitchInfo:
        return SwitchInfo(
            name=self.name, model="SimSwitch-24P", vendor="switchctl",
            firmware="1.0.0", uptime_s=int(time.time() - self._boot),
            port_count=len(self._ports), poe_budget_w=self.poe_budget_w,
            poe_used_w=self._poe_used(),
        )

    def ports(self) -> List[Port]:
        for p in self._ports.values():
            self._refresh_oper(p)
            if p.oper_up:  # make counters move for live-looking stats
                p.counters.rx_bytes += random.randint(0, 5000)
                p.counters.tx_bytes += random.randint(0, 5000)
                p.counters.rx_packets += random.randint(0, 40)
                p.counters.tx_packets += random.randint(0, 40)
        return list(self._ports.values())

    def port(self, name: str) -> Port:
        self.ports()
        return self._get(name)

    def vlans(self) -> List[Vlan]:
        return sorted(self._vlans.values(), key=lambda v: v.vid)

    def mac_table(self) -> List[MacEntry]:
        return list(self._macs)

    # ---- port control -----------------------------------------------
    def set_port_admin(self, name: str, up: bool) -> None:
        p = self._get(name)
        p.admin_up = bool(up)
        if not up and p.poe_enabled:
            p.poe_watts = 0.0
        self._refresh_oper(p)

    def set_port_description(self, name: str, text: str) -> None:
        if len(text) > 64:
            raise ValidationError("description too long (max 64)")
        self._get(name).description = text

    def set_port_speed(self, name: str, speed_mbps: int, duplex: str = "full") -> None:
        if speed_mbps not in VALID_SPEEDS:
            raise ValidationError(f"speed must be one of {VALID_SPEEDS}")
        if duplex not in ("full", "half", "auto"):
            raise ValidationError("duplex must be full, half or auto")
        if speed_mbps >= 1000 and duplex == "half":
            raise ValidationError("half duplex not allowed at 1G and above")
        p = self._get(name)
        p.speed_mbps, p.duplex = speed_mbps, duplex

    def set_poe(self, name: str, enabled: bool) -> None:
        p = self._get(name)
        if not p.poe_capable:
            raise SwitchError(f"{name} does not support PoE")
        if enabled and not p.poe_enabled:
            if self._poe_used() + POE_WATTS_PER_PORT > self.poe_budget_w:
                raise SwitchError("PoE budget exceeded")
            p.poe_watts = POE_WATTS_PER_PORT if p.admin_up else 0.0
        elif not enabled:
            p.poe_watts = 0.0
        p.poe_enabled = bool(enabled)

    # ---- VLAN control -----------------------------------------------
    def create_vlan(self, vid: int, name: str = "") -> None:
        valid_vlan(vid)
        if vid in self._vlans:
            raise SwitchError(f"VLAN {vid} already exists")
        self._vlans[vid] = Vlan(vid, name or f"VLAN{vid:04d}")

    def delete_vlan(self, vid: int) -> None:
        valid_vlan(vid)
        if vid == 1:
            raise SwitchError("cannot delete default VLAN 1")
        if vid not in self._vlans:
            raise SwitchError(f"VLAN {vid} does not exist")
        for p in self._ports.values():
            if p.mode == "access" and p.access_vlan == vid:
                raise SwitchError(f"VLAN {vid} still used by {p.name}")
            if p.mode == "trunk" and vid in p.trunk_vlans:
                p.trunk_vlans.remove(vid)
        del self._vlans[vid]

    def set_access_vlan(self, name: str, vid: int) -> None:
        valid_vlan(vid)
        if vid not in self._vlans:
            raise SwitchError(f"VLAN {vid} does not exist")
        p = self._get(name)
        p.mode, p.access_vlan, p.trunk_vlans = "access", vid, []
        for m in self._macs:
            if m.port == name:
                m.vlan = vid

    def set_trunk(self, name: str, allowed: List[int], native: int = 1) -> None:
        for v in list(allowed) + [native]:
            valid_vlan(v)
            if v not in self._vlans:
                raise SwitchError(f"VLAN {v} does not exist")
        p = self._get(name)
        p.mode, p.trunk_vlans, p.native_vlan = "trunk", sorted(set(allowed)), native

    # ---- extras for the simulator ----------------------------------
    def plug_device(self, name: str, mac: str) -> None:
        """Simulate a device being connected to a port."""
        p = self._get(name)
        vid = p.access_vlan if p.mode == "access" else p.native_vlan
        self._macs.append(MacEntry(normalize_mac(mac), vid, name))
        self._refresh_oper(p)

    def unplug_device(self, name: str) -> None:
        self._get(name)
        self._macs = [m for m in self._macs if m.port != name]
        self._refresh_oper(self._ports[name])

    def reboot(self) -> None:
        self._boot = time.time()
