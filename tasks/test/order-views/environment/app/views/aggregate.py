"""The view: order totals per customer, kept up to date change by change."""

import threading
from collections import defaultdict

EMPTY = {"orders": 0, "amount_cents": 0, "last_order_ms": None}


class CustomerTotals:
    def __init__(self):
        self.lock = threading.Lock()
        self.orders = {}                          # order_id -> row
        self.totals = defaultdict(lambda: dict(EMPTY))
        self.applied_lsn = 0

    def apply_batch(self, events: list[dict], through_lsn: int) -> set:
        """Apply a batch of changes; return the customers whose totals may have changed."""
        affected = set()
        with self.lock:
            for event in events:
                order_id = event["order_id"]
                if event["op"] == "delete":
                    old = self.orders.pop(order_id, None)
                    if old:
                        t = self.totals[old["customer"]]
                        t["orders"] -= 1
                        t["amount_cents"] -= old["amount_cents"]
                        affected.add(old["customer"])
                    continue
                row = event["row"]
                old = self.orders.get(order_id)
                t = self.totals[row["customer"]]
                if old:
                    t["amount_cents"] -= old["amount_cents"]
                else:
                    t["orders"] += 1
                t["amount_cents"] += row["amount_cents"]
                t["last_order_ms"] = max(t["last_order_ms"] or 0, row["created_ms"])
                self.orders[order_id] = row
                affected.add(row["customer"])
            self.applied_lsn = through_lsn
        return affected

    def get(self, customer: str) -> dict:
        with self.lock:
            return dict(self.totals.get(customer, EMPTY))
