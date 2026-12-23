#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone cache: currency in the key, a TTL, and invalidation on update.
set -e

cat > /app/orders/cache.py <<'EOF'
"""Redis cache for computed order totals."""

import os

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

TTL_SECONDS = 300
ENABLED = os.environ.get("CACHE_ENABLED", "1") != "0"

client = redis.Redis(
    host=os.environ.get("REDIS_HOST", "127.0.0.1"),
    port=int(os.environ.get("REDIS_PORT", "6379")),
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
    retry=Retry(NoBackoff(), 1),
)


def _key(order_id: int, currency: str) -> str:
    return f"order:{order_id}:{currency}"


def check_connection() -> None:
    """Raise if the cache is enabled and Redis cannot be reached."""
    if ENABLED:
        client.ping()


def get_total(order_id: int, currency: str) -> str | None:
    if not ENABLED:
        return None
    try:
        return client.get(_key(order_id, currency))
    except redis.RedisError:
        return None


def set_total(order_id: int, currency: str, total: str) -> None:
    if not ENABLED:
        return
    try:
        client.set(_key(order_id, currency), total, ex=TTL_SECONDS)
    except redis.RedisError:
        pass


def forget(order_id: int) -> None:
    """Drop the cached totals of an order in every currency."""
    if not ENABLED:
        return
    try:
        keys = list(client.scan_iter(match=_key(order_id, "*")))
        if keys:
            client.delete(*keys)
    except redis.RedisError:
        pass
EOF

cat > /app/orders/main.py <<'EOF'
"""Orders API: routes."""

from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from orders import cache, health, pricing, store


@asynccontextmanager
async def lifespan(app: FastAPI):
    cache.check_connection()
    yield


app = FastAPI(title="orders-api", lifespan=lifespan)
app.include_router(health.router)


class Item(BaseModel):
    sku: str
    quantity: int = Field(ge=1)
    unit_price: Decimal = Field(ge=0)


class Coupon(BaseModel):
    type: Literal["percent", "fixed"]
    value: Decimal = Field(ge=0)


class OrderUpdate(BaseModel):
    items: list[Item] = Field(min_length=1)
    coupon: Coupon | None = None


@app.get("/orders")
def list_orders():
    return {"orders": store.list_ids()}


@app.get("/orders/{order_id}")
def get_order(order_id: int, currency: str = "USD"):
    currency = currency.upper()
    if currency not in pricing.RATES:
        raise HTTPException(status_code=400, detail="unsupported currency")
    order = store.get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")

    total = cache.get_total(order_id, currency)
    if total is None:
        total = pricing.order_total(order, currency)
        cache.set_total(order_id, currency, total)
    return {"id": order_id, "currency": currency, "total": total}


@app.put("/orders/{order_id}")
def update_order(order_id: int, update: OrderUpdate):
    order = store.update(order_id, update.model_dump(mode="json"))
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    cache.forget(order_id)
    return order
EOF
