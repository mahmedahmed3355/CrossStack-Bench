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

    total = cache.get_total(order_id)
    if total is None:
        total = pricing.order_total(order, currency)
        cache.set_total(order_id, total)
    return {"id": order_id, "currency": currency, "total": total}


@app.put("/orders/{order_id}")
def update_order(order_id: int, update: OrderUpdate):
    order = store.update(order_id, update.model_dump(mode="json"))
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    return order
