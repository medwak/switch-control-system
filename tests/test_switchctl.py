import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from switchctl.api import _Registry, make_handler
from switchctl.cli import main
from switchctl.drivers import make_driver
from switchctl.drivers.cli_ssh import _columns
from switchctl.models import (SwitchError, ValidationError, normalize_mac,
                              parse_vlan_list)
from switchctl.drivers.sim import SimulatedSwitch


class ModelTests(unittest.TestCase):
    def test_vlan_list(self):
        self.assertEqual(parse_vlan_list("10,20,30-32"), [10, 20, 30, 31, 32])
        with self.assertRaises(ValidationError):
            parse_vlan_list("0")
        with self.assertRaises(ValidationError):
            parse_vlan_list("5000")
        with self.assertRaises(ValidationError):
            parse_vlan_list("9-3")

    def test_mac(self):
        self.assertEqual(normalize_mac("AABB.CCDD.EEFF"), "aa:bb:cc:dd:ee:ff")
        with self.assertRaises(ValidationError):
            normalize_mac("nope")


class SimTests(unittest.TestCase):
    def setUp(self):
        self.sw = SimulatedSwitch(port_count=8, poe_ports=4, poe_budget_w=20)

    def test_admin_and_link(self):
        self.assertTrue(self.sw.port("Gi1/0/1").oper_up)
        self.sw.set_port_admin("Gi1/0/1", False)
        p = self.sw.port("Gi1/0/1")
        self.assertFalse(p.admin_up)
        self.assertFalse(p.oper_up)

    def test_unknown_port(self):
        with self.assertRaises(ValidationError):
            self.sw.set_port_admin("Gi9/9/9", True)

    def test_vlans(self):
        self.sw.create_vlan(10, "staff")
        with self.assertRaises(SwitchError):
            self.sw.create_vlan(10)
        self.sw.set_access_vlan("Gi1/0/2", 10)
        self.assertEqual(self.sw.port("Gi1/0/2").access_vlan, 10)
        with self.assertRaises(SwitchError):
            self.sw.delete_vlan(10)  # still in use
        self.sw.set_access_vlan("Gi1/0/2", 1)
        self.sw.delete_vlan(10)
        with self.assertRaises(SwitchError):
            self.sw.delete_vlan(1)
        with self.assertRaises(SwitchError):
            self.sw.set_access_vlan("Gi1/0/2", 99)

    def test_trunk(self):
        self.sw.create_vlan(10); self.sw.create_vlan(20)
        self.sw.set_trunk("Gi1/0/8", [10, 20], native=1)
        p = self.sw.port("Gi1/0/8")
        self.assertEqual((p.mode, p.trunk_vlans), ("trunk", [10, 20]))
        with self.assertRaises(SwitchError):
            self.sw.set_trunk("Gi1/0/8", [77])

    def test_poe_budget(self):
        self.sw.set_poe("Gi1/0/1", True)
        self.sw.set_poe("Gi1/0/2", True)
        with self.assertRaises(SwitchError):
            self.sw.set_poe("Gi1/0/3", True)  # 3 x 7.5 W > 20 W
        with self.assertRaises(SwitchError):
            self.sw.set_poe("Gi1/0/8", True)  # not PoE capable
        self.sw.set_poe("Gi1/0/1", False)
        self.sw.set_poe("Gi1/0/3", True)

    def test_speed(self):
        self.sw.set_port_speed("Gi1/0/1", 100, "half")
        with self.assertRaises(ValidationError):
            self.sw.set_port_speed("Gi1/0/1", 1000, "half")
        with self.assertRaises(ValidationError):
            self.sw.set_port_speed("Gi1/0/1", 123)

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s.json")
            a = SimulatedSwitch(port_count=4, state_file=f)
            a.create_vlan(30, "iot"); a.set_port_description("Gi1/0/1", "uplink")
            a.save_config()
            b = SimulatedSwitch(port_count=4, state_file=f)
            self.assertIn(30, [v.vid for v in b.vlans()])
            self.assertEqual(b.port("Gi1/0/1").description, "uplink")

    def test_plug(self):
        self.sw.plug_device("Gi1/0/5", "de:ad:be:ef:00:01")
        self.assertTrue(self.sw.port("Gi1/0/5").oper_up)
        self.sw.unplug_device("Gi1/0/5")
        self.assertFalse(self.sw.port("Gi1/0/5").oper_up)


class CliParseTests(unittest.TestCase):
    def test_columns(self):
        h = "Port      Name               Status       Vlan"
        cols = _columns(h, ["Port", "Name", "Status", "Vlan"])
        line = "Gi1/0/1   uplink to core     connected    trunk"
        self.assertEqual([line[a:b].strip() for a, b in cols],
                         ["Gi1/0/1", "uplink to core", "connected", "trunk"])

    def test_injection_blocked(self):
        from switchctl.drivers.cli_ssh import CliSwitch
        sw = CliSwitch("h", "u")
        with self.assertRaises(ValidationError):
            sw.set_port_admin("Gi1/0/1\nreload", True)
        with self.assertRaises(ValidationError):
            sw.set_port_description("Gi1/0/1", "x\nreload")


class CommandLineTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "c.json")
            with open(cfg, "w") as f:
                json.dump({"switches": {"t": {"driver": "sim", "ports": 4,
                                              "poe_ports": 2,
                                              "state_file": os.path.join(d, "st.json")}}}, f)
            self.assertEqual(main(["-c", cfg, "vlan-add", "10", "--name", "lab"]), 0)
            self.assertEqual(main(["-c", cfg, "access", "Gi1/0/2", "10"]), 0)
            self.assertEqual(main(["-c", cfg, "disable", "Gi1/0/3"]), 0)
            self.assertEqual(main(["-c", cfg, "ports"]), 0)
            self.assertEqual(main(["-c", cfg, "vlan-add", "10"]), 1)  # duplicate
            sw = make_driver(json.load(open(cfg))["switches"]["t"])
            self.assertEqual(sw.port("Gi1/0/2").access_vlan, 10)
            self.assertFalse(sw.port("Gi1/0/3").admin_up)


class ApiTests(unittest.TestCase):
    def setUp(self):
        reg = _Registry({"t": {"driver": "sim", "ports": 4, "poe_ports": 2}})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(reg, "secret"))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def call(self, method, path, body=None, token="secret"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_auth(self):
        self.assertEqual(self.call("GET", "/switches", token=None)[0], 401)
        self.assertEqual(self.call("GET", "/switches", token="bad")[0], 401)
        self.assertEqual(self.call("GET", "/switches"), (200, ["t"]))

    def test_control(self):
        port = urllib.parse.quote("Gi1/0/2", safe="")
        self.assertEqual(self.call("POST", f"/switches/t/ports/{port}/admin", {"up": False})[0], 200)
        code, p = self.call("GET", f"/switches/t/ports/{port}")
        self.assertEqual((code, p["admin_up"]), (200, False))
        self.assertEqual(self.call("POST", "/switches/t/vlans", {"vid": 10})[0], 200)
        self.assertEqual(self.call("POST", "/switches/t/vlans", {"vid": 10})[0], 409)
        self.assertEqual(self.call("POST", "/switches/t/vlans", {"vid": 9999})[0], 400)
        self.assertEqual(self.call("POST", "/switches/t/vlans", {})[0], 400)
        self.assertEqual(self.call("DELETE", "/switches/t/vlans/10")[0], 200)
        self.assertEqual(self.call("GET", "/switches/nope/info")[0], 404)
        self.assertEqual(self.call("POST", f"/switches/t/ports/{port}/bogus", {})[0], 404)


if __name__ == "__main__":
    unittest.main()
