"""Read Shopify order exports and product customs data."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from .common import (D, ZERO, InputError, Table, boolean, country, currency, hs_code,
                     integer, norm, num, origin_code, parse_day, percent)


@dataclass
class Line:
    sku: str
    name: str
    quantity: int
    unit_price: Decimal
    discount: Decimal = ZERO

    @property
    def gross(self) -> Decimal:
        return self.unit_price * self.quantity

    @property
    def net(self) -> Decimal:
        return self.gross - self.discount


@dataclass
class Order:
    name: str
    country: str
    currency: str
    lines: List[Line]
    shipping: Decimal = ZERO
    insurance: Decimal = ZERO
    recorded_tax: Decimal = ZERO
    prices_include_vat: bool = False
    day: Optional[date] = None
    b2b: bool = False
    excise: bool = False
    warnings: List[str] = field(default_factory=list)
    parent_order: str = ""
    parcel: str = ""
    import_day: Optional[date] = None
    removed_units: int = 0


@dataclass
class Product:
    sku: str
    hs_code: str = ""
    origin: str = ""
    customs_value: Optional[Decimal] = None
    currency: str = ""
    duty_rate: Optional[Decimal] = None
    vat_rates: Dict[str, Decimal] = field(default_factory=dict)
    excise: bool = False
    preferential: bool = False
    unsupported_tariff: str = ""


def allocate(amount: Decimal, weights: List[Decimal]) -> List[Decimal]:
    if not weights:
        return []
    total = sum(weights, ZERO)
    if total == 0:
        weights = [D(1)] * len(weights)
        total = D(len(weights))
    last = max(i for i, w in enumerate(weights) if w != 0)
    out = [ZERO] * len(weights)
    used = ZERO
    for i, w in enumerate(weights):
        if i == last:
            continue
        out[i] = amount * w / total
        used += out[i]
    out[last] = amount - used
    return out


def load_products(path: str, data: dict, encoding="utf-8-sig") -> Dict[str, Product]:
    t = Table(path, encoding)
    cols = {
        "sku": t.require("sku", "sku", "Variant SKU", "Lineitem sku"),
        "hs": t.find("hs_code", "HS", "HS code", "Variant Harmonized System Code", "Harmonized System Code", "Variant HS Code"),
        "origin": t.find("country_of_origin", "origin", "Country/Region of origin", "Country Code of Origin", "Variant Country of Origin"),
        "value": t.find("customs_value"),
        "currency": t.find("currency", "customs_currency"),
        "duty": t.find("duty_rate"),
        "vat": t.find("vat_rate"),
        "excise": t.find("excise"),
        "preferential": t.find("preferential"),
    }
    handle = t.find("Handle", "URL handle")
    allowed = {
        "sku", "variantsku", "lineitemsku", "hscode", "hs", "variantharmonizedsystemcode",
        "harmonizedsystemcode", "varianthscode", "countryoforigin", "origin",
        "countryregionoforigin", "countrycodeoforigin", "variantcountryoforigin",
        "customsvalue", "currency", "customscurrency", "dutyrate", "vatrate", "excise",
        "preferential", "notes", "description",
    }
    if handle is None:
        unknown = [h for h in t.headers if h and norm(h) not in allowed]
        if unknown:
            raise InputError(f"{path}: unknown product column(s): {', '.join(unknown)}")

    products: Dict[str, Product] = {}
    for r in t.rows:
        sku = r.get(cols["sku"])
        if not sku:
            if handle is not None:
                continue
            raise InputError(f"{r.where}: missing SKU")
        if sku in products:
            raise InputError(f"{r.where}: duplicate product SKU {sku!r}")
        p = Product(sku=sku)
        p.hs_code = hs_code(r.get(cols["hs"]), r.where + " HS code")
        p.origin = origin_code(r.get(cols["origin"]), r.where)
        if r.get(cols["currency"]):
            p.currency = currency(r.get(cols["currency"]), r.where)
        if r.get(cols["value"]):
            p.customs_value = num(r.get(cols["value"]), r.where + " customs_value")
        if r.get(cols["duty"]):
            p.duty_rate = percent(r.get(cols["duty"]), r.where + " duty_rate")
        vat = r.get(cols["vat"])
        if vat:
            # Either one rate for every destination, or DE:7; FR:5.5.
            if ":" in vat:
                for part in vat.split(";"):
                    if not part.strip():
                        continue
                    if ":" not in part:
                        raise InputError(f"{r.where}: invalid vat_rate {vat!r}; use DE:7;FR:5.5")
                    c, v = part.split(":", 1)
                    code = country(c, data)
                    if not code:
                        raise InputError(f"{r.where}: unknown EU country {c!r} in vat_rate")
                    if code in p.vat_rates:
                        raise InputError(f"{r.where}: duplicate VAT rate for {code}")
                    p.vat_rates[code] = percent(v, r.where + " vat_rate")
            else:
                p.vat_rates["*"] = percent(vat, r.where + " vat_rate")
            if any(v > 100 for v in p.vat_rates.values()):
                raise InputError(f"{r.where}: VAT rate cannot exceed 100%")
        p.excise = boolean(r.get(cols["excise"]), r.where + " excise")
        p.preferential = boolean(r.get(cols["preferential"]), r.where + " preferential")
        products[sku] = p
    return products


def load_orders(paths, data: dict, default_currency=None, encoding="utf-8-sig") -> Tuple[List[Order], List[dict], List[str]]:
    orders: List[Order] = []
    skipped: List[dict] = []
    warnings: List[str] = []
    seen = set()
    for path in paths:
        t = Table(path, encoding)
        cols = {
            "name": t.require("Name", "Name", "Order", "Order name", "Order number"),
            "country": t.require("Shipping Country", "Shipping Country", "Shipping Country Code", "Shipping Country/Region", "Country"),
            "quantity": t.require("Lineitem quantity", "Lineitem quantity", "Quantity"),
            "price": t.require("Lineitem price", "Lineitem price", "Unit price"),
            "sku": t.find("Lineitem sku", "SKU"),
            "item": t.find("Lineitem name", "Item name"),
            "shipping": t.find("Shipping", "Shipping price", "Shipping cost"),
            "currency": t.find("Currency"),
            "line_discount": t.find("Lineitem discount"),
            "discount": t.find("Discount Amount"),
            "requires": t.find("Lineitem requires shipping"),
            "cancelled": t.find("Cancelled at", "Canceled at"),
            "status": t.find("Financial Status"),
            "taxes": t.find("Taxes"),
            "included": t.find("Taxes Included"),
            "created": t.find("Created at", "Date"),
            "refunds": t.find("Refunded Amount"),
        }
        if cols["shipping"] is None:
            warnings.append(f"{path}: no Shipping column; shipping is treated as zero.")
        groups: Dict[str, list] = {}
        for r in t.rows:
            name = r.get(cols["name"])
            if not name:
                raise InputError(f"{r.where}: missing order name")
            groups.setdefault(name, []).append(r)

        for name, group in groups.items():
            where = f"{group[0].where} (order {name})"
            if name in seen:
                raise InputError(f"{where}: order appears in more than one input file")
            seen.add(name)

            def get(key):
                values = [r.get(cols[key]) for r in group if r.get(cols[key])]
                if not values:
                    return ""
                first = values[0]
                for v in values[1:]:
                    if v == first:
                        continue
                    numeric = key in ("shipping", "discount", "taxes", "refunds")
                    if numeric and num(v, f"{where} {key}") == num(first, f"{where} {key}"):
                        continue
                    if not numeric and v.casefold() == first.casefold():
                        continue
                    raise InputError(f"{where}: conflicting values for {key}")
                return first

            status = get("status").lower()
            dest = get("country")
            code = country(dest, data)
            reason = None
            if get("cancelled") or status in ("voided", "cancelled", "canceled"):
                reason = "cancelled or voided"
            elif status == "refunded":
                reason = "fully refunded"
            elif not dest:
                reason = "missing shipping country"
            elif not code:
                reason = f"non-EU destination ({dest})"
            if reason:
                skipped.append({"order": name, "reason": reason})
                if reason == "missing shipping country":
                    warnings.append(f"{where}: missing shipping country; order skipped.")
                continue

            lines: List[Line] = []
            line_discounts = False
            digital = 0
            gross_digital = ZERO
            for r in group:
                qr, pr = r.get(cols["quantity"]), r.get(cols["price"])
                sku, item = r.get(cols["sku"]), r.get(cols["item"])
                if not qr and not pr and not sku and not item:
                    continue
                quantity = integer(qr, r.where + " quantity")
                price = ZERO if quantity == 0 and not pr else num(pr, r.where + " price")
                ld = r.get(cols["line_discount"])
                discount = num(ld, r.where + " line discount") if ld else ZERO
                if ld:
                    line_discounts = True
                line = Line(sku=sku, name=item, quantity=quantity, unit_price=price, discount=discount)
                if discount > line.gross and quantity:
                    raise InputError(f"{r.where}: line discount exceeds line value")
                if quantity == 0:
                    continue
                if not boolean(r.get(cols["requires"]), r.where + " requires shipping", default=True):
                    digital += 1
                    gross_digital += line.net
                    continue
                lines.append(line)
            if not lines:
                skipped.append({"order": name, "reason": "no physical items to ship"})
                continue

            order_warnings = []
            if digital:
                order_warnings.append(f"Excluded {digital} line item(s) marked as not requiring shipping.")
            order_discount_raw = get("discount")
            if order_discount_raw:
                total_discount = num(order_discount_raw, where + " discount")
                allocated = sum((l.discount for l in lines), ZERO)
                remaining = total_discount - allocated
                if remaining > 0 and digital and not line_discounts:
                    order_warnings.append(
                        "Order-level discount could not be split between physical and digital items; "
                        "the discount was applied to physical items.")
                if remaining > 0 and not (digital and line_discounts):
                    capacity = [l.net for l in lines]
                    available = sum(capacity, ZERO)
                    if remaining > available:
                        order_warnings.append(
                            "Order discount exceeds the goods value; goods value was reduced to zero. "
                            "Check whether part of the discount applies to shipping.")
                        remaining = available
                    if available:
                        for l, extra in zip(lines, allocate(remaining, capacity)):
                            l.discount += extra
                elif remaining > 0:
                    order_warnings.append(
                        "Order-level discount differs from physical line discounts in a mixed physical/digital order; "
                        "physical line discounts were used.")
                elif remaining < 0 and cols["line_discount"] is not None:
                    order_warnings.append("Line discounts exceed the order-level discount; line discounts were used.")

            row_currency = get("currency")
            if row_currency:
                cur = currency(row_currency, where)
                if default_currency and cur != default_currency:
                    raise InputError(f"{where}: order currency {cur} conflicts with --currency {default_currency}")
            elif default_currency:
                cur = default_currency
            else:
                raise InputError(f"{where}: no currency; add a Currency column or pass --currency USD (or the relevant currency)")

            ship = num(get("shipping"), where + " shipping") if get("shipping") else ZERO
            tax = num(get("taxes"), where + " taxes") if get("taxes") else ZERO
            refund = num(get("refunds"), where + " refunds") if get("refunds") else ZERO
            if status == "partially_refunded" or refund > 0:
                order_warnings.append("Order has a refund; estimate uses the original line items. Recalculate the actual parcel if contents changed.")
            day = None
            created = get("created")
            if created:
                day = parse_day(created[:10], where + " created at")
            included = boolean(get("included"), where + " taxes included")
            orders.append(Order(name=name, country=code, currency=cur, lines=lines, shipping=ship,
                                recorded_tax=tax, prices_include_vat=included, day=day,
                                warnings=order_warnings))
    return orders, skipped, warnings
