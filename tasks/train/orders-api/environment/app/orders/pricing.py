"""Order total calculation."""

TAX_RATE = 0.14

# Units of each currency per 1 USD.
RATES = {
    "USD": 1.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "EGP": 48.50,
}


def _discount(amount: float, coupon: dict | None) -> float:
    if not coupon:
        return 0.0
    value = float(coupon["value"])
    if coupon["type"] == "percent":
        return amount * value / 100
    return min(value, amount)


def order_total(order: dict, currency: str) -> str:
    """Return the order total in `currency` as a string with two decimals."""
    subtotal = 0.0
    tax = 0.0
    for item in order["items"]:
        line = float(item["unit_price"]) * item["quantity"]
        subtotal += line
        tax += round(line * TAX_RATE, 2)

    total = subtotal + tax
    total -= _discount(total, order.get("coupon"))
    return f"{round(total * RATES[currency], 2):.2f}"
