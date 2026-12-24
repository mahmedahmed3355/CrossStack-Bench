#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement totals are exact decimals rounded once, half up
# Totals in binary floats with round(): off by a cent on some orders.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat > /app/orders/pricing.py <<'PY'
"""Order total calculation (floats)."""

TAX_RATE = 0.14
RATES = {"USD": 1.0, "EUR": 0.92, "GBP": 0.79, "EGP": 48.50}


def order_total(order: dict, currency: str) -> str:
    subtotal = sum(float(item["unit_price"]) * item["quantity"] for item in order["items"])
    coupon = order.get("coupon")
    if coupon and coupon["type"] == "percent":
        subtotal -= subtotal * float(coupon["value"]) / 100
    elif coupon:
        subtotal -= min(float(coupon["value"]), subtotal)
    return f"{round(subtotal * (1 + TAX_RATE) * RATES[currency], 2):.2f}"
PY
