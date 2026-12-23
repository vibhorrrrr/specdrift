"""A small hand-written client for the Ledgerly payments API."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# (method, path, query, json body) -> parsed JSON response
Transport = Callable[[str, str, "dict[str, Any] | None", "dict[str, Any] | None"], dict]


class Ledgerly:
    def __init__(self, transport: Transport):
        self._send = transport

    def create_charge(self, amount_cents: int, email: str, description: str = "") -> dict:
        body = {"amount_cents": amount_cents, "customer_email": email, "description": description}
        return self._send("POST", "/charges", None, body)

    def get_charge(self, charge_id: str) -> dict:
        return self._send("GET", f"/charges/{charge_id}", None, None)

    def list_charges(self, limit: int = 10) -> list[dict]:
        page = self._send("GET", "/charges", {"limit": limit}, None)
        return page["data"]

    def total_collected(self, limit: int = 100) -> int:
        return sum(c["amount_cents"] for c in self.list_charges(limit) if c["status"] == "succeeded")

    def net_of_fees(self, charge_id: str) -> int:
        charge = self.get_charge(charge_id)
        return charge["amount_cents"] - charge["fee_cents"]

    def receipt_line(self, charge_id: str) -> str:
        charge = self.get_charge(charge_id)
        return f"{charge['customer_email']}: {charge['amount_cents'] / 100:.2f}"
