"""
Author: Luke Vogel

CRM adapter: read-only, permitted-field customer lookups.

The AI and the agent console need a little customer context (recent order status, rewards
balance) to give personal answers. They get it through this adapter instead of reading the CRM
directly, and the adapter only ever returns the permitted fields listed below. Street
addresses, payment details, and other sensitive fields are never loaded, so they cannot leak
into a chat reply, a log, or a language model prompt.

DemoCRMAdapter reads data/crm_demo.json. A production deployment implements CRMAdapter for the
real CRM; nothing else in the app needs to change.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

PERMITTED_ORDER_FIELDS = (
    "order_number",
    "status",
    "placed_on",
    "carrier",
    "tracking_number",
    "estimated_delivery",
    "items",
)
ORDER_NUMBER_PATTERN = re.compile(r"\bTW-\d{5}\b", re.IGNORECASE)


@dataclass(frozen=True)
class OrderSummary:
    order_number: str
    status: str
    placed_on: str
    carrier: str | None = None
    tracking_number: str | None = None
    estimated_delivery: str | None = None
    items: tuple[str, ...] = ()


@dataclass(frozen=True)
class RewardsSummary:
    tier: str
    points: int


@dataclass(frozen=True)
class CustomerProfile:
    display_name: str | None = None
    member_since: str | None = None
    rewards: RewardsSummary | None = None
    orders: tuple[OrderSummary, ...] = field(default_factory=tuple)

    def find_order(self, order_number: str) -> OrderSummary | None:
        wanted = order_number.upper()
        return next((order for order in self.orders if order.order_number == wanted), None)


class CRMAdapter(Protocol):
    def get_profile(self, email: str) -> CustomerProfile | None: ...


def _parse_order(raw: dict) -> OrderSummary:
    permitted = {key: raw.get(key) for key in PERMITTED_ORDER_FIELDS}
    permitted["items"] = tuple(permitted["items"] or ())
    return OrderSummary(**permitted)


class DemoCRMAdapter:
    """Loads demo customer records from a JSON file, keeping only permitted fields."""

    def __init__(self, records: dict[str, dict]) -> None:
        self._profiles: dict[str, CustomerProfile] = {}
        for email, raw in records.items():
            rewards = raw.get("rewards")
            self._profiles[email.strip().lower()] = CustomerProfile(
                display_name=raw.get("display_name"),
                member_since=raw.get("member_since"),
                rewards=RewardsSummary(rewards["tier"], int(rewards["points"]))
                if rewards
                else None,
                orders=tuple(_parse_order(order) for order in raw.get("orders", [])),
            )

    @classmethod
    def from_json(cls, path: str | Path) -> "DemoCRMAdapter":
        path = Path(path)
        if not path.exists():
            logger.warning("CRM data file %s not found; customer lookups are disabled.", path)
            return cls({})
        return cls(json.loads(path.read_text(encoding="utf-8"))["customers"])

    def get_profile(self, email: str) -> CustomerProfile | None:
        return self._profiles.get(email.strip().lower())
