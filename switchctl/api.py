"""Small JSON HTTP API (standard library only).

GET  /switches
GET  /switches/<sw>/info | ports | vlans | macs
GET  /switches/<sw>/ports/<port>
POST /switches/<sw>/ports/<port>/admin    {"up": true}
POST /switches/<sw>/ports/<port>/description {"text": "..."}
POST /switches/<sw>/ports/<port>/speed    {"mbps": 1000, "duplex": "full"}
POST /switches/<sw>/ports/<port>/poe      {"enabled": true}
POST /switches/<sw>/ports/<port>/access   {"vlan": 10}
POST /switches/<sw>/ports/<port>/trunk    {"allowed": [10,20], "native": 1}
POST /switches/<sw>/vlans                 {"vid": 10, "name": "staff"}
DELETE /switches/<sw>/vlans/<vid>
POST /switches/<sw>/save
Port names contain '/', so URL-encode them (Gi1%2F0%2F1).
"""
from __future__ import annotations

import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional
from urllib.parse import unquote

from .drivers import make_driver
from .models import SwitchError, ValidationError


class _Registry:
    """Keeps one connected driver per switch, serialised by a lock."""

    def __init__(self, switches: Dict[str, dict]):
        self.cfg = switches
        self._drivers: Dict[str, object] = {}
        self._locks = {n: threading.Lock() for n in switches}

    def names(self):
        return list(self.cfg)

    def lock(self, name: str):
        return self._locks[name]

    def get(self, name: str):
        if name not in self.cfg:
            raise ValidationError(f"unknown switch: {name}")
        if name not in self._drivers:
            d = make_driver(self.cfg[name])
            d.connect()
            self._drivers[name] = d
        return self._drivers[name]


def make_handler(reg: _Registry, token: Optional[str]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):  # quiet
            pass

        def _send(self, code: int, body) -> None:
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authed(self) -> bool:
            if not token:
                return True
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got, f"Bearer {token}")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                raise ValidationError("body too large")
            if not n:
                return {}
            try:
                data = json.loads(self.rfile.read(n))
            except ValueError as e:
                raise ValidationError("invalid JSON body") from e
            if not isinstance(data, dict):
                raise ValidationError("JSON body must be an object")
            return data

        def _handle(self, method: str) -> None:
            if not self._authed():
                return self._send(401, {"error": "unauthorized"})
            parts = [unquote(p) for p in self.path.split("?")[0].strip("/").split("/")]
            try:
                if parts == ["switches"] and method == "GET":
                    return self._send(200, reg.names())
                if len(parts) < 3 or parts[0] != "switches":
                    return self._send(404, {"error": "not found"})
                name, rest = parts[1], parts[2:]
                if name not in reg.cfg:
                    return self._send(404, {"error": f"unknown switch {name}"})
                body = self._body() if method in ("POST", "DELETE") else {}
                with reg.lock(name):
                    sw = reg.get(name)
                    res = self._route(sw, method, rest, body)
                if res is None:
                    return self._send(404, {"error": "not found"})
                self._send(200, res)
            except ValidationError as e:
                self._send(400, {"error": str(e)})
            except NotImplementedError as e:
                self._send(501, {"error": str(e)})
            except SwitchError as e:
                self._send(409, {"error": str(e)})
            except (KeyError, TypeError, ValueError) as e:
                self._send(400, {"error": f"bad request: {e}"})

        def _route(self, sw, method, rest, body):
            if method == "GET":
                if rest == ["info"]:
                    return sw.info().to_dict()
                if rest == ["ports"]:
                    return [p.to_dict() for p in sw.ports()]
                if rest == ["vlans"]:
                    return [v.to_dict() for v in sw.vlans()]
                if rest == ["macs"]:
                    return [m.to_dict() for m in sw.mac_table()]
                if len(rest) == 2 and rest[0] == "ports":
                    return sw.port(rest[1]).to_dict()
                return None
            if method == "POST":
                if rest == ["save"]:
                    sw.save_config(); return {"ok": True}
                if rest == ["vlans"]:
                    sw.create_vlan(int(body["vid"]), str(body.get("name", ""))); return {"ok": True}
                if len(rest) == 3 and rest[0] == "ports":
                    port, action = rest[1], rest[2]
                    if action == "admin":
                        sw.set_port_admin(port, bool(body["up"]))
                    elif action == "description":
                        sw.set_port_description(port, str(body["text"]))
                    elif action == "speed":
                        sw.set_port_speed(port, int(body["mbps"]), str(body.get("duplex", "full")))
                    elif action == "poe":
                        sw.set_poe(port, bool(body["enabled"]))
                    elif action == "access":
                        sw.set_access_vlan(port, int(body["vlan"]))
                    elif action == "trunk":
                        sw.set_trunk(port, [int(v) for v in body["allowed"]], int(body.get("native", 1)))
                    else:
                        return None
                    if hasattr(sw, "state_file"):
                        sw.save_config()
                    return {"ok": True}
                return None
            if method == "DELETE" and len(rest) == 2 and rest[0] == "vlans":
                sw.delete_vlan(int(rest[1])); return {"ok": True}
            return None

        def do_GET(self): self._handle("GET")
        def do_POST(self): self._handle("POST")
        def do_DELETE(self): self._handle("DELETE")

    return Handler


def serve(switches: Dict[str, dict], host: str = "127.0.0.1", port: int = 8080,
          token: Optional[str] = None) -> None:
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise SwitchError("refusing to listen on a non-local address without --token")
    srv = ThreadingHTTPServer((host, port), make_handler(_Registry(switches), token))
    print(f"switchctl API on http://{host}:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
