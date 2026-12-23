#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone api: exact decimal totals, coupon before tax, one rounding.
set -e

cat > /app/orders/pricing.py <<'EOF'
"""Order total calculation."""

from decimal import ROUND_HALF_UP, Decimal

TAX_RATE = Decimal("0.14")

# Units of each currency per 1 USD.
RATES = {
    "USD": Decimal("1"),
    "EUR": Decimal("0.92"),
    "GBP": Decimal("0.79"),
    "EGP": Decimal("48.50"),
}


def _discount(subtotal: Decimal, coupon: dict | None) -> Decimal:
    if not coupon:
        return Decimal(0)
    value = Decimal(coupon["value"])
    if coupon["type"] == "percent":
        return subtotal * value / 100
    return min(value, subtotal)


def order_total(order: dict, currency: str) -> str:
    """Return the order total in `currency` as a string with two decimals."""
    subtotal = sum(
        (Decimal(item["unit_price"]) * item["quantity"] for item in order["items"]),
        Decimal(0),
    )
    subtotal -= _discount(subtotal, order.get("coupon"))
    total = subtotal * (1 + TAX_RATE) * RATES[currency]
    return str(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
EOF
