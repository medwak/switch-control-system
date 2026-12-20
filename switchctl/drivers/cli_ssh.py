"""Real-switch driver using SSH and the vendor CLI (Cisco IOS style) via netmiko.

Install the dependency with:  pip install netmiko
Works with Cisco IOS / IOS-XE and compatible CLIs (device_type="cisco_ios").
"""
from __future__ import annotations

import re
from typing import List

from ..base import SwitchDriver
from ..models import (MacEntry, Port, SwitchError, SwitchInfo,
                      ValidationError, Vlan, normalize_mac, valid_vlan)

_PORT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9/.\-]*$")


def _check_port(name: str) -> str:
    if not _PORT_RE.match(name):
        raise ValidationError(f"invalid port name: {name!r}")
    return name


def _check_text(text: str) -> str:
    if any(c in text for c in "\r\n"):
        raise ValidationError("newlines not allowed in values")
    return text


def _columns(header: str, names: List[str]) -> List[tuple]:
    """Return (start, end) offsets for each named column in a fixed-width table."""
    starts = [header.index(n) for n in names]
    ends = starts[1:] + [None]
    return list(zip(starts, ends))


class CliSwitch(SwitchDriver):
    def __init__(self, host: str, username: str, password: str = "",
                 device_type: str = "cisco_ios", secret: str = "", port: int = 22):
        self._params = dict(device_type=device_type, host=host, username=username,
                            password=password, secret=secret, port=port)
        self._host = host
        self._conn = None

    # ---- connection -------------------------------------------------
    def connect(self) -> None:
        try:
            from netmiko import ConnectHandler
        except ImportError as e:
            raise SwitchError("netmiko is required: pip install netmiko") from e
        try:
            self._conn = ConnectHandler(**self._params)
            if self._params.get("secret"):
                self._conn.enable()
        except Exception as e:  # netmiko raises several exception types
            raise SwitchError(f"cannot connect to {self._host}: {e}") from e

    def close(self) -> None:
        if self._conn:
            self._conn.disconnect()
            self._conn = None

    def _show(self, cmd: str) -> str:
        if not self._conn:
            raise SwitchError("not connected")
        return self._conn.send_command(cmd)

    def _config(self, cmds: List[str]) -> None:
        if not self._conn:
            raise SwitchError("not connected")
        out = self._conn.send_config_set(cmds)
        if "% Invalid" in out or "% Incomplete" in out or "% Ambiguous" in out:
            raise SwitchError(f"switch rejected command: {out.strip()}")

    # ---- inspection -------------------------------------------------
    def info(self) -> SwitchInfo:
        out = self._show("show version")
        host = re.search(r"^(\S+) uptime is", out, re.M)
        model = re.search(r"[Mm]odel [Nn]umber\s*:\s*(\S+)", out)
        ver = re.search(r"Version\s+([\w.()\-]+)", out)
        return SwitchInfo(
            name=host.group(1) if host else self._host,
            model=model.group(1) if model else "",
            vendor="cisco", firmware=ver.group(1) if ver else "",
            port_count=len(self.ports()),
        )

    def ports(self) -> List[Port]:
        lines = [l for l in self._show("show interfaces status").splitlines() if l.strip()]
        if not lines:
            return []
        header = lines[0]
        cols = _columns(header, ["Port", "Name", "Status", "Vlan", "Duplex", "Speed"])
        ports: List[Port] = []
        for i, line in enumerate(lines[1:], start=1):
            f = [line[a:b].strip() for a, b in cols]
            name, desc, status, vlan, duplex, speed = f
            m = re.match(r"[a-zA-Z-]*?(\d+)", speed.replace("a-", ""))
            speed_mbps = int(m.group(1)) if m else 0
            if speed.endswith("G") or "G" in speed.replace("a-", ""):
                speed_mbps *= 1000
            trunk = vlan == "trunk"
            ports.append(Port(
                index=i, name=name, description=desc,
                admin_up=status != "disabled",
                oper_up=status == "connected",
                speed_mbps=speed_mbps,
                duplex=duplex.replace("a-", "") or "auto",
                mode="trunk" if trunk else "access",
                access_vlan=int(vlan) if vlan.isdigit() else 1,
            ))
        return ports

    def port(self, name: str) -> Port:
        _check_port(name)
        for p in self.ports():
            if p.name.lower() == name.lower():
                return p
        raise ValidationError(f"unknown port: {name}")

    def vlans(self) -> List[Vlan]:
        out = self._show("show vlan brief")
        vlans = []
        for line in out.splitlines():
            m = re.match(r"^(\d+)\s+(\S+)\s+(active|act/unsup|suspended)", line)
            if m:
                vlans.append(Vlan(int(m.group(1)), m.group(2)))
        return vlans

    def mac_table(self) -> List[MacEntry]:
        out = self._show("show mac address-table")
        entries = []
        for line in out.splitlines():
            m = re.match(r"^\s*(\d+)\s+([0-9a-fA-F.]{14})\s+\S+\s+(\S+)", line)
            if m:
                entries.append(MacEntry(normalize_mac(m.group(2)), int(m.group(1)), m.group(3)))
        return entries

    # ---- port control -----------------------------------------------
    def set_port_admin(self, name: str, up: bool) -> None:
        self._config([f"interface {_check_port(name)}",
                      "no shutdown" if up else "shutdown"])

    def set_port_description(self, name: str, text: str) -> None:
        self._config([f"interface {_check_port(name)}",
                      f"description {_check_text(text)}"])

    def set_port_speed(self, name: str, speed_mbps: int, duplex: str = "full") -> None:
        if duplex not in ("full", "half", "auto"):
            raise ValidationError("duplex must be full, half or auto")
        cmds = [f"interface {_check_port(name)}", f"speed {speed_mbps}"]
        cmds.append(f"duplex {duplex}")
        self._config(cmds)

    def set_poe(self, name: str, enabled: bool) -> None:
        self._config([f"interface {_check_port(name)}",
                      "power inline auto" if enabled else "power inline never"])

    # ---- VLAN control -----------------------------------------------
    def create_vlan(self, vid: int, name: str = "") -> None:
        cmds = [f"vlan {valid_vlan(vid)}"]
        if name:
            cmds.append(f"name {_check_text(name)}")
        self._config(cmds)

    def delete_vlan(self, vid: int) -> None:
        if valid_vlan(vid) == 1:
            raise SwitchError("cannot delete default VLAN 1")
        self._config([f"no vlan {vid}"])

    def set_access_vlan(self, name: str, vid: int) -> None:
        self._config([f"interface {_check_port(name)}",
                      "switchport mode access",
                      f"switchport access vlan {valid_vlan(vid)}"])

    def set_trunk(self, name: str, allowed: List[int], native: int = 1) -> None:
        allowed_str = ",".join(str(valid_vlan(v)) for v in allowed) or "none"
        self._config([f"interface {_check_port(name)}",
                      "switchport mode trunk",
                      f"switchport trunk native vlan {valid_vlan(native)}",
                      f"switchport trunk allowed vlan {allowed_str}"])

    # ---- config -----------------------------------------------------
    def save_config(self) -> None:
        if not self._conn:
            raise SwitchError("not connected")
        self._conn.save_config()

    def reboot(self) -> None:
        if not self._conn:
            raise SwitchError("not connected")
        self._conn.send_command_timing("reload")
        self._conn.send_command_timing("\n")
