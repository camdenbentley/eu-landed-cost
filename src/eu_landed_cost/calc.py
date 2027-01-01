"""Offline import duty and VAT estimates."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional

from .common import D, ZERO, InputError, country, currency, fmt, num, parse_day, plain, q
from .inputs import Order, Product, allocate
from .rates import load_json, period_for, resolve_tariff

DISCLAIMER = "Estimate only; not tax, customs or legal advice. Confirm amounts with your carrier or customs adviser."
HUNDRED = D(100)


class Exchange:
    """Exchange rates expressed as EUR for one unit of each currency."""

    def __init__(self, rates: Optional[Dict[str, Decimal]] = None, generic: Optional[Decimal] = None):
        self.rates: Dict[str, Decimal] = dict(rates or {})
        self.generic = generic
        self.generic_currency: Optional[str] = None

    def rate(self, cur: str) -> Decimal:
        cur = currency(cur)
        if cur == "EUR":
            return D(1)
        if cur in self.rates:
            return self.rates[cur]
        if self.generic is not None:
            if self.generic_currency is None:
                self.generic_currency = cur
            if self.generic_currency != cur:
                raise InputError(
                    f"a bare --eur-rate cannot cover both {self.generic_currency} and {cur}; "
                    f"use --eur-rate {self.generic_currency}=... --eur-rate {cur}=... or --exchange-file")
            return self.generic
        raise InputError(f"no exchange rate for {cur}; pass --eur-rate {cur}=<EUR per 1 {cur}> or --exchange-file FILE")


def exchange_rate(v, where):
    x = num(v, where)
    if x <= 0:
        raise InputError(f"{where}: exchange rate must be greater than zero")
    return x


def build_exchange(values=None, path=None) -> Exchange:
    rates: Dict[str, Decimal] = {}

    def add(c, v, where, replace=False):
        c = currency(c, where)
        x = exchange_rate(v, where)
        if c == "EUR" and x != 1:
            raise InputError(f"{where}: EUR to EUR must be 1")
        if c in rates and not replace and rates[c] != x:
            raise InputError(f"{where}: conflicting exchange rates for {c}")
        rates[c] = x

    if path:
        obj = load_json(path)
        if not isinstance(obj, dict):
            raise InputError(f'{path}: expected a JSON object such as {{"USD": "0.90"}} (EUR per unit)')
        for c, v in obj.items():
            add(c, v, f"{path} {c}")
    generic = None
    cli = set()
    for v in values or []:
        if "=" in v:
            c, x = v.split("=", 1)
            c = currency(c, "--eur-rate")
            if c in cli:
                raise InputError(f"--eur-rate: duplicate currency {c}")
            cli.add(c)
            add(c, x, "--eur-rate", replace=True)
        else:
            if generic is not None:
                raise InputError("--eur-rate: only one bare rate is allowed")
            generic = exchange_rate(v, "--eur-rate")
    if generic is not None and cli:
        raise InputError("--eur-rate: do not mix a bare rate with CURRENCY=RATE values")
    return Exchange(rates, generic)




@dataclass
class Options:
    day: date = field(default_factory=date.today)
    use_order_date: bool = False
    mode: str = "ddp"
    ioss: bool = False
    absorb_customs: bool = False
    declaration: str = "H7"
    default_duty_rate: Optional[Decimal] = None
    prices_include_vat: bool = False
    duty_excludes_shipping: bool = False
    carrier_fee: Decimal = ZERO
    deduct_recorded_tax: bool = False


def vat_of(product: Optional[Product], dest: str, data: dict) -> Decimal:
    if product:
        if dest in product.vat_rates:
            return product.vat_rates[dest]
        if "*" in product.vat_rates:
            return product.vat_rates["*"]
    return D(str(data["countries"][dest]["standard_vat"]))


def calculate(order: Order, data: dict, exchange: Exchange, products: Optional[Dict[str, Product]] = None,
              options: Optional[Options] = None) -> dict:
    o = options or Options()
    products = products or {}
    dest = country(order.country, data)
    if dest is None:
        raise InputError(f"order {order.name}: {order.country!r} is not an EU member state")
    day = o.day
    if order.import_day is not None:
        day = order.import_day
    elif o.use_order_date:
        if order.day is None:
            raise InputError(f"order {order.name}: --use-order-date requires a Created at date")
        day = order.day
    p = period_for(data, day)
    fx = exchange.rate(order.currency)
    warnings = list(order.warnings)

    def warn(msg):
        if msg not in warnings:
            warnings.append(msg)

    if day >= parse_day(data["ioss"]["planned_change"]):
        warn("This date is on or after 2028-07-01, when the temporary flat duty is scheduled to end and IOSS may expand. "
             "The calculation uses scheduled normal tariffs and the previously recorded IOSS threshold; verify and update the rules.")
    elif day > parse_day(data["verified_on"]) and (day - parse_day(data["verified_on"])).days > 90:
        warn(f"Rate data was last verified on {data['verified_on']}; check for changes.")

    lines = [l for l in order.lines if l.quantity > 0]
    if not lines:
        raise InputError(f"order {order.name}: no items")

    items = []
    missing_products = []
    for idx, l in enumerate(lines):
        prod = products.get(l.sku) if l.sku else None
        if products and prod is None:
            label = l.sku or l.name or f"line {idx + 1}"
            if label not in missing_products:
                missing_products.append(label)
        vr = vat_of(prod, dest, data)
        items.append({
            "line": l, "product": prod,
            "hs": prod.hs_code if prod else "",
            "origin": prod.origin if prod else "",
            "vat_rate": vr,
            "sale": l.net * fx,
        })
    if missing_products:
        warn("No product mapping for: " + ", ".join(missing_products) + ".")

    weights = [i["sale"] for i in items]
    if not sum(weights, ZERO):
        weights = [D(i["line"].quantity) for i in items]
    shipping = order.shipping * fx
    insurance = order.insurance * fx
    ship_parts = allocate(shipping, weights)
    ins_parts = allocate(insurance, weights)
    included_vat = ZERO
    inclusive = order.prices_include_vat or o.prices_include_vat
    if inclusive:
        shipping = insurance = ZERO
        for idx, it in enumerate(items):
            divisor = 1 + it["vat_rate"] / HUNDRED
            before = it["sale"] + ship_parts[idx] + ins_parts[idx]
            it["sale"] /= divisor
            ship_parts[idx] /= divisor
            ins_parts[idx] /= divisor
            included_vat += before - (it["sale"] + ship_parts[idx] + ins_parts[idx])
            shipping += ship_parts[idx]
            insurance += ins_parts[idx]

    for it in items:
        prod = it["product"]
        it["value"] = it["sale"]
        if prod and prod.customs_value is not None:
            pfx = exchange.rate(prod.currency or order.currency)
            it["value"] = prod.customs_value * it["line"].quantity * pfx

    sale_total = sum((i["sale"] for i in items), ZERO)
    intrinsic = sum((i["value"] for i in items), ZERO)
    low = intrinsic <= D(str(p["low_value_threshold_eur"]))
    low_mode = p["low_value_mode"] if low else "normal"

    excise = order.excise or any(i["product"] and i["product"].excise for i in items)
    reasons = []
    if intrinsic > D(str(data["ioss"]["threshold_eur"])):
        reasons.append(f"goods value exceeds €{plain(data['ioss']['threshold_eur'])}")
    if excise:
        reasons.append("contains excise goods")
    if order.b2b:
        reasons.append("business-to-business order")
    if day < parse_day(data["ioss"]["from"]):
        reasons.append("IOSS was not yet available")
    eligible = not reasons
    use_ioss = o.ioss and eligible
    if o.ioss and not eligible:
        warn("IOSS requested but order is not eligible: " + "; ".join(reasons) + ".")
    if excise:
        warn("Excise duties are not calculated; add them separately and include them in the VAT base.")

    digits = {"H7": 6, "H6": 8, "H1": 10}[o.declaration]

    # Assign each line to a declaration group.
    for idx, it in enumerate(items):
        prod = it["product"]
        l = it["line"]
        pref = bool(prod and prod.preferential)
        if low_mode == "flat" and pref and not use_ioss:
            it["regime"] = "normal"
            warn("Preferential tariff requested: confirm that the goods qualify and are declared on an H1 declaration. "
                 "The grouping for these goods follows H1 rules.")
        else:
            it["regime"] = low_mode
        if it["hs"]:
            n = 10 if (pref and it["regime"] == "normal" and low_mode == "flat") else digits
            code = it["hs"][:n]
            it["group"] = (it["regime"], "hs", code, it["origin"])
            if len(it["hs"]) < n and (low_mode == "flat" or D(str(p["handling_fee_eur"])) > 0):
                warn(f"HS code {it['hs']} is shorter than the {n} digits used for this declaration; grouping uses the digits provided.")
        else:
            identity = ("sku", l.sku) if l.sku else (("name", l.name) if l.name else ("line", str(idx)))
            it["group"] = (it["regime"], "unclassified", identity, it["origin"])

    groups: Dict[object, List[dict]] = {}
    for it in items:
        groups.setdefault(it["group"], []).append(it)
    if any(not i["hs"] for i in items) and (low_mode == "flat" or D(str(p["handling_fee_eur"])) > 0):
        if len(items) > 1 or not items[0]["line"].name.startswith("Quick order"):
            warn("Some items have no HS code. Each distinct SKU (or item name) without a code is counted as a separate customs item.")

    total_shipping = shipping + insurance

    missing_duty = []
    flat_groups = [g for g in groups.values() if g[0]["regime"] == "flat"]
    for g in groups.values():
        if g[0]["regime"] == "flat":
            parts = allocate(D(str(p["flat_duty_eur"])), [i["value"] for i in g])
            for it, part in zip(g, parts):
                it["duty"] = part
                it["duty_rate"] = None

    for idx, it in enumerate(items):
        it["duty_rate"] = it.get("duty_rate")
        if it["regime"] == "exempt":
            it["duty"] = ZERO
        elif it["regime"] == "normal":
            prod = it["product"]
            unsupported = None
            if prod and prod.unsupported_tariff:
                rate = None
                unsupported = prod.unsupported_tariff
            elif prod and prod.duty_rate is not None:
                rate = prod.duty_rate
            else:
                rate, unsupported = resolve_tariff(data, it["hs"], it["origin"], day)
            if unsupported:
                warn(unsupported)
            elif rate is None:
                rate = o.default_duty_rate
            if rate is None:
                l = it["line"]
                label = l.sku or l.name or f"line {idx + 1}"
                if label not in missing_duty:
                    missing_duty.append(label)
                it["duty"] = ZERO
            else:
                base = it["value"]
                if not o.duty_excludes_shipping:
                    base += ship_parts[idx] + ins_parts[idx]
                it["duty"] = base * rate / HUNDRED
                it["duty_rate"] = rate

    flat_duty = D(str(p["flat_duty_eur"])) * len(flat_groups)
    ad_valorem = sum((i["duty"] for i in items if i["regime"] == "normal"), ZERO)
    duty = q(flat_duty + ad_valorem)
    handling = q(D(str(p["handling_fee_eur"])) * len(groups))

    exclude_charges_from_vat = use_ioss and o.absorb_customs
    vat_groups: Dict[Decimal, Decimal] = {}
    handler_parts = [ZERO] * len(items)
    pos = {id(it): idx for idx, it in enumerate(items)}
    for g in groups.values():
        parts = allocate(D(str(p["handling_fee_eur"])), [i["value"] for i in g])
        for it, part in zip(g, parts):
            handler_parts[pos[id(it)]] = part

    for idx, it in enumerate(items):
        base = it["value"] + ship_parts[idx] + ins_parts[idx]
        if not exclude_charges_from_vat:
            base += it["duty"] + handler_parts[idx]
        # VAT on sales: if a declared customs value is lower than the actual selling price,
        # use the selling price so the sale VAT is not understated.
        if it["sale"] > it["value"]:
            base += it["sale"] - it["value"]
        vr = it["vat_rate"]
        vat_groups[vr] = vat_groups.get(vr, ZERO) + base

    if any(i["sale"] != i["value"] for i in items):
        warn("A supplied customs value differs from the selling price. The threshold and duty use the customs value; "
             "VAT uses the higher of the two values.")

    breakdown = []
    vat = ZERO
    for vr in sorted(vat_groups):
        b = vat_groups[vr]
        amount = q(b * vr / HUNDRED)
        vat += amount
        breakdown.append({"rate_percent": plain(vr), "base_eur": fmt(b), "vat_eur": fmt(amount)})
    vat_base = sum(vat_groups.values(), ZERO)
    carrier = q(o.carrier_fee)

    # Determine how much tax the customer has already paid to the merchant.
    already = included_vat
    if o.deduct_recorded_tax:
        recorded = order.recorded_tax * fx
        already = max(already, recorded)
    elif order.recorded_tax > 0 and not inclusive:
        warn(f"Shopify already records tax of {order.currency} {fmt(order.recorded_tax)} on this order. "
             "It has not been deducted; use --deduct-recorded-tax if that tax is EU VAT.")

    complete = not missing_duty
    if not complete:
        warn("Missing duty rate for: " + ", ".join(missing_duty) +
             ". Add product duty rates, tariff entries, or --default-duty-rate. Totals are withheld.")

    if o.mode == "ddp":
        if o.absorb_customs:
            collect = vat
        else:
            collect = duty + handling + vat
        note = ("DDP: collect the recommended amount before buying the label and arrange DDP clearance with your carrier. "
                "You are responsible for paying import charges.")
        if use_ioss:
            note = ("DDP with IOSS: collect and remit VAT through IOSS, and give the IOSS number to your carrier. "
                    + ("You absorb duty and handling fees." if o.absorb_customs else
                       "Collect duty and handling fees before buying the label."))
    else:
        collect = vat if use_ioss else ZERO
        if use_ioss:
            note = ("DDU with IOSS: collect VAT at checkout and remit it through IOSS. "
                    "The remaining duty and fees are settled at import; confirm with your carrier who will be billed.")
        else:
            note = ("DDU/DAP: the customer pays import charges on delivery and may also pay a carrier clearance fee. "
                    "Tell the customer before purchase; parcels may be refused if charges are unexpected.")
        if low_mode == "flat":
            note += (" The Commission states that the €3 duty is normally paid by the customs declarant "
                     "(seller, importer or representative), not directly by the consumer.")
    if o.mode == "ddp":
        collect += carrier

    # Deduct amounts already paid only from the VAT portion.
    deducted = min(q(already), vat)
    if o.mode == "ddp" or use_ioss:
        collect -= deducted
    else:
        deducted = ZERO
    if collect < 0:
        collect = ZERO

    total = sale_total + total_shipping + duty + handling + vat + carrier

    def money(x):
        return fmt(x) if complete else None

    regime = low_mode
    if low_mode == "flat" and any(i["regime"] == "normal" for i in items):
        regime = "mixed"
    return {
        "order": order.name,
        "date": day.isoformat(),
        "country": dest,
        "country_name": data["countries"][dest]["name"],
        "currency": order.currency,
        "eur_per_currency_unit": plain(fx),
        "goods_eur": fmt(sale_total),
        "customs_goods_eur": fmt(intrinsic),
        "shipping_eur": fmt(shipping),
        "insurance_eur": fmt(insurance),
        "units": sum(l.quantity for l in lines),
        "customs_items": len(groups),
        "ioss_eligible": eligible,
        "ioss_used": use_ioss,
        "ioss_reason": "eligible consumer shipment" if eligible else "; ".join(reasons),
        "duty_regime": regime,
        "duty_eur": money(duty),
        "handling_fee_eur": fmt(handling),
        "vat_base_eur": money(vat_base),
        "vat_eur": money(vat),
        "vat_breakdown": breakdown if complete else [],
        "carrier_fee_eur": fmt(carrier),
        "import_charges_eur": money(duty + handling + vat + carrier),
        "landed_cost_eur": money(total),
        "mode": o.mode,
        "already_paid_vat_eur": fmt(deducted),
        "collect_at_checkout_eur": money(collect),
        "collect_at_checkout_order_currency": money(q(collect) / fx),
        "customer_at_delivery_eur": money((duty + handling + vat + carrier - (vat if use_ioss else ZERO))
                                          if o.mode == "ddu" else ZERO),
        "status": "ok" if complete else "incomplete",
        "note": note,
        "warnings": warnings,
    }


def summarize(results: List[dict]) -> dict:
    countries: Dict[str, dict] = {}
    keys = ["goods_eur", "shipping_eur", "duty_eur", "handling_fee_eur", "vat_eur",
            "carrier_fee_eur", "import_charges_eur", "landed_cost_eur", "collect_at_checkout_eur"]

    def new():
        d = {"orders": 0, "incomplete_orders": 0, "ioss_eligible_orders": 0}
        for k in keys:
            d[k] = ZERO
        return d

    total = new()
    for r in results:
        c = countries.setdefault(r["country"], new())
        for target in (c, total):
            if r["status"] != "ok":
                target["incomplete_orders"] += 1
                continue
            target["orders"] += 1
            target["ioss_eligible_orders"] += int(r["ioss_eligible"])
            for k in keys:
                target[k] += D(r[k])

    def finish(d):
        return {k: fmt(v) if isinstance(v, Decimal) else v for k, v in d.items()}

    return {
        "countries": {k: finish(countries[k]) for k in sorted(countries)},
        "total": finish(total),
    }
