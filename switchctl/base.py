"""Abstract driver interface every switch backend implements."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional

from .models import MacEntry, Port, SwitchInfo, Vlan


class SwitchDriver(ABC):
    """Uniform control surface for a managed network switch."""

    def connect(self) -> None:
        """Open the connection (no-op for stateless drivers)."""

    def close(self) -> None:
        """Close the connection."""

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- inspection -------------------------------------------------
    @abstractmethod
    def info(self) -> SwitchInfo: ...

    @abstractmethod
    def ports(self) -> List[Port]: ...

    @abstractmethod
    def port(self, name: str) -> Port: ...

    @abstractmethod
    def vlans(self) -> List[Vlan]: ...

    @abstractmethod
    def mac_table(self) -> List[MacEntry]: ...

    # ---- port control -----------------------------------------------
    @abstractmethod
    def set_port_admin(self, name: str, up: bool) -> None: ...

    @abstractmethod
    def set_port_description(self, name: str, text: str) -> None: ...

    @abstractmethod
    def set_port_speed(self, name: str, speed_mbps: int, duplex: str = "full") -> None: ...

    @abstractmethod
    def set_poe(self, name: str, enabled: bool) -> None: ...

    # ---- VLAN control -----------------------------------------------
    @abstractmethod
    def create_vlan(self, vid: int, name: str = "") -> None: ...

    @abstractmethod
    def delete_vlan(self, vid: int) -> None: ...

    @abstractmethod
    def set_access_vlan(self, name: str, vid: int) -> None: ...

    @abstractmethod
    def set_trunk(self, name: str, allowed: List[int], native: int = 1) -> None: ...

    # ---- config -----------------------------------------------------
    @abstractmethod
    def save_config(self) -> None: ...

    def reboot(self) -> None:
        raise NotImplementedError("reboot not supported by this driver")
