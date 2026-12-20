"""Command line interface:  python -m switchctl <command> ..."""
from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .config import load_config
from .drivers import make_driver
from .models import SwitchError, parse_vlan_list


def _table(rows: List[List[str]], headers: List[str]) -> str:
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)] if rows else [len(h) for h in headers]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    lines = [fmt.format(*headers), fmt.format(*["-" * w for w in widths])]
    lines += [fmt.format(*[str(c) for c in r]) for r in rows]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="switchctl", description="Network switch control")
    p.add_argument("-c", "--config", help="path to switchctl.json")
    p.add_argument("-s", "--switch", default=None, help="switch name from config (default: first)")
    p.add_argument("--json", action="store_true", help="JSON output")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info", help="switch summary")
    sub.add_parser("ports", help="list all ports")
    sp = sub.add_parser("port", help="show one port"); sp.add_argument("name")
    for c, h in (("enable", "admin-enable a port"), ("disable", "admin-disable a port")):
        sp = sub.add_parser(c, help=h); sp.add_argument("name")
    sp = sub.add_parser("desc", help="set port description")
    sp.add_argument("name"); sp.add_argument("text")
    sp = sub.add_parser("speed", help="set port speed/duplex")
    sp.add_argument("name"); sp.add_argument("mbps", type=int)
    sp.add_argument("--duplex", default="full", choices=["full", "half", "auto"])
    sp = sub.add_parser("poe", help="PoE on/off")
    sp.add_argument("name"); sp.add_argument("state", choices=["on", "off"])
    sub.add_parser("vlans", help="list VLANs")
    sp = sub.add_parser("vlan-add", help="create VLAN")
    sp.add_argument("vid", type=int); sp.add_argument("--name", default="")
    sp = sub.add_parser("vlan-del", help="delete VLAN"); sp.add_argument("vid", type=int)
    sp = sub.add_parser("access", help="make port an access port in a VLAN")
    sp.add_argument("name"); sp.add_argument("vid", type=int)
    sp = sub.add_parser("trunk", help="make port a trunk")
    sp.add_argument("name"); sp.add_argument("allowed", help="e.g. 10,20,30-35")
    sp.add_argument("--native", type=int, default=1)
    sub.add_parser("macs", help="MAC address table")
    sub.add_parser("save", help="save running config")
    sub.add_parser("reboot", help="reboot switch")
    sp = sub.add_parser("serve", help="run JSON HTTP API")
    sp.add_argument("--host", default="127.0.0.1"); sp.add_argument("--port", type=int, default=8080)
    sp.add_argument("--token", help="require 'Authorization: Bearer <token>'")
    sp = sub.add_parser("plug", help="(sim only) connect a device to a port")
    sp.add_argument("name"); sp.add_argument("mac")
    sp = sub.add_parser("unplug", help="(sim only) disconnect device from a port")
    sp.add_argument("name")
    return p


def run(args: argparse.Namespace) -> int:
    switches = load_config(args.config)
    if args.cmd == "serve":
        from .api import serve
        serve(switches, args.host, args.port, args.token)
        return 0

    name = args.switch or next(iter(switches))
    if name not in switches:
        raise SwitchError(f"unknown switch {name!r}; have: {', '.join(switches)}")
    out = print

    with make_driver(switches[name]) as sw:
        c = args.cmd
        data = None
        if c == "info":
            data = sw.info().to_dict()
            text = "\n".join(f"{k:12} {v}" for k, v in data.items())
        elif c == "ports":
            ports = sw.ports()
            data = [p.to_dict() for p in ports]
            text = _table([[p.name, "up" if p.admin_up else "DOWN", "up" if p.oper_up else "down",
                            p.mode, p.access_vlan if p.mode == "access" else "trunk",
                            p.speed_mbps, "on" if p.poe_enabled else "-", p.description]
                           for p in ports],
                          ["PORT", "ADMIN", "LINK", "MODE", "VLAN", "MBPS", "POE", "DESCRIPTION"])
        elif c == "port":
            data = sw.port(args.name).to_dict()
            text = json.dumps(data, indent=2)
        elif c in ("enable", "disable"):
            sw.set_port_admin(args.name, c == "enable"); text = f"{args.name} {c}d"
        elif c == "desc":
            sw.set_port_description(args.name, args.text); text = "ok"
        elif c == "speed":
            sw.set_port_speed(args.name, args.mbps, args.duplex); text = "ok"
        elif c == "poe":
            sw.set_poe(args.name, args.state == "on"); text = f"PoE {args.state} on {args.name}"
        elif c == "vlans":
            v = sw.vlans(); data = [x.to_dict() for x in v]
            text = _table([[x.vid, x.name] for x in v], ["VID", "NAME"])
        elif c == "vlan-add":
            sw.create_vlan(args.vid, args.name); text = f"VLAN {args.vid} created"
        elif c == "vlan-del":
            sw.delete_vlan(args.vid); text = f"VLAN {args.vid} deleted"
        elif c == "access":
            sw.set_access_vlan(args.name, args.vid); text = "ok"
        elif c == "trunk":
            sw.set_trunk(args.name, parse_vlan_list(args.allowed), args.native); text = "ok"
        elif c == "macs":
            m = sw.mac_table(); data = [x.to_dict() for x in m]
            text = _table([[x.mac, x.vlan, x.port] for x in m], ["MAC", "VLAN", "PORT"])
        elif c == "save":
            sw.save_config(); text = "configuration saved"
        elif c == "reboot":
            sw.reboot(); text = "rebooting"
        elif c in ("plug", "unplug"):
            if not hasattr(sw, "plug_device"):
                raise SwitchError("plug/unplug only available on the simulator")
            if c == "plug":
                sw.plug_device(args.name, args.mac)
            else:
                sw.unplug_device(args.name)
            text = "ok"
        else:  # pragma: no cover
            raise SwitchError(f"unhandled command {c}")

        # the simulator keeps state between CLI runs via its state file
        if c not in ("info", "ports", "port", "vlans", "macs", "save", "reboot") and hasattr(sw, "state_file"):
            sw.save_config()

        out(json.dumps(data, indent=2) if args.json and data is not None else text)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except SwitchError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except NotImplementedError as e:
        print(f"unsupported: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
