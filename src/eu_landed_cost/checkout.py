"""Generate price-band estimates for manual checkout configuration."""
from __future__ import annotations

from decimal import ROUND_FLOOR

from .calc import Options, calculate
from .common import D, ZERO, InputError, country, fmt, num, q
from .inputs import Line, Order, Product

CENT = D("0.01")


def checkout_rows(data, exchange, cur, bands, shipping=ZERO, categories=1, countries=None,
                  options=None, hs="", origin="", products_duty=None):
    o = options or Options()
    fx = exchange.rate(cur)
    if countries:
        selected = []
        for c in countries:
            code = country(c, data)
            if not code:
                raise InputError(f"checkout-table: {c!r} is not an EU member state")
            if code not in selected:
                selected.append(code)
    else:
        selected = sorted(data["countries"])

    edges = []
    for b in bands:
        x = num(b, "band")
        if x <= 0:
            raise InputError("checkout-table: band limits must be greater than zero")
        if x != q(x):
            raise InputError("checkout-table: band limits can have at most two decimal places")
        edges.append(x)
    if not edges:
        raise InputError("checkout-table: provide at least one band")
    if edges != sorted(set(edges)):
        raise InputError("checkout-table: band limits must be strictly increasing")

    from .rates import period_for
    period = period_for(data, o.day)
    # Split bands wherever the duty or IOSS regime changes.
    for threshold in {D(str(period["low_value_threshold_eur"])), D(str(data["ioss"]["threshold_eur"]))}:
        limit = ((threshold / fx) / CENT).to_integral_value(rounding=ROUND_FLOOR) * CENT
        if ZERO < limit < edges[-1] and limit not in edges:
            edges.append(limit)
    edges.sort()

    rows = []
    warnings = []
    for code in selected:
        low = ZERO
        for high in edges:
            lines = []
            products = {}
            for i in range(categories):
                # Separate synthetic categories, even if they share a user-supplied HS code.
                sku = f"BAND-{i+1}"
                lines.append(Line(sku=sku, name=f"Quick order category {i+1}", quantity=1,
                                  unit_price=high if i == 0 else ZERO))
                products[sku] = Product(sku=sku, duty_rate=None)
            order = Order(name="checkout", country=code, currency=cur, lines=lines, shipping=shipping)

            # Calculate with a product file only when an HS-based tariff is needed.
            if hs:
                from .rates import resolve_tariff
                rate, unsupported = resolve_tariff(data, hs, origin, o.day)
                if unsupported and products_duty is None:
                    for pr in products.values():
                        pr.unsupported_tariff = unsupported
                for pr in products.values():
                    pr.duty_rate = products_duty if products_duty is not None else rate
            elif products_duty is not None:
                for pr in products.values():
                    pr.duty_rate = products_duty

            r = calculate(order, data, exchange, products, o)
            for w in r["warnings"]:
                if "no HS code" in w or w.startswith("Rate data"):
                    if w.startswith("Rate data") and w not in warnings:
                        warnings.append(w)
                    continue
                if w not in warnings:
                    warnings.append(w)
            rows.append({
                "country": code,
                "country_name": data["countries"][code]["name"],
                "min_goods": fmt(low),
                "max_goods": fmt(high),
                "currency": cur,
                "vat_percent": fmt(D(str(data["countries"][code]["standard_vat"]))),
                "categories": categories,
                "ioss_eligible": r["ioss_eligible"],
                "duty_regime": r["duty_regime"],
                "duty_eur": r["duty_eur"],
                "handling_fee_eur": r["handling_fee_eur"],
                "vat_eur": r["vat_eur"],
                "collect_eur": r["collect_at_checkout_eur"],
                "collect": r["collect_at_checkout_order_currency"],
                "status": r["status"],
            })
            low = high + CENT
    return rows, warnings
