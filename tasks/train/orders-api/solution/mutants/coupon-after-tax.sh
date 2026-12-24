#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# forge-mutant: must-fail api
# forge-mutant: requirement the coupon comes off before tax
# A fixed coupon taken off after tax instead of before.
set -e
for step in /solution/steps/*.sh; do bash "$step"; done
cat >> /app/orders/pricing.py <<'PY'


def order_total(order: dict, currency: str) -> str:
    subtotal = sum((Decimal(i["unit_price"]) * i["quantity"] for i in order["items"]), Decimal(0))
    coupon = order.get("coupon")
    taxed = subtotal * (1 + TAX_RATE)
    if coupon and coupon["type"] == "percent":
        taxed -= taxed * Decimal(coupon["value"]) / 100
    elif coupon:
        taxed -= min(Decimal(coupon["value"]), taxed)
    return str((taxed * RATES[currency]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
PY
