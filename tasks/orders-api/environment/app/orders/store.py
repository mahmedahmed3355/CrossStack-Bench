"""Order storage: loaded from a JSON file at startup, updates kept in memory."""

import json
import os
import threading

DATA_FILE = os.environ.get("ORDERS_DATA", "/app/data/orders.json")

_lock = threading.Lock()

with open(DATA_FILE, encoding="utf-8") as f:
    _orders = {order["id"]: order for order in json.load(f)}


def list_ids() -> list[int]:
    return sorted(_orders)


def get(order_id: int) -> dict | None:
    return _orders.get(order_id)


def update(order_id: int, changes: dict) -> dict | None:
    with _lock:
        order = _orders.get(order_id)
        if order is None:
            return None
        _orders[order_id] = {**order, **changes}
        return _orders[order_id]
