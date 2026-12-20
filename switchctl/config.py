"""Load switch definitions from a JSON config file."""
from __future__ import annotations

import json
import os
from typing import Dict

from .models import SwitchError

DEFAULT_PATHS = ("./switchctl.json", os.path.expanduser("~/.config/switchctl.json"))

DEFAULT_CONFIG = {
    "switches": {
        "sim": {"driver": "sim", "name": "sim-sw1", "ports": 24, "poe_ports": 8,
                "state_file": os.path.expanduser("~/.switchctl_sim.json")}
    }
}


def load_config(path: str | None = None) -> Dict[str, dict]:
    candidates = [path] if path else list(DEFAULT_PATHS)
    for p in candidates:
        if p and os.path.exists(p):
            try:
                with open(p) as f:
                    data = json.load(f)
            except ValueError as e:
                raise SwitchError(f"invalid JSON in {p}: {e}") from e
            if "switches" not in data:
                raise SwitchError(f"{p}: missing 'switches' section")
            return data["switches"]
    if path:
        raise SwitchError(f"config file not found: {path}")
    return DEFAULT_CONFIG["switches"]
