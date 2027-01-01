"""Apply item-level packing plans to imported orders."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Dict, List

from .common import D, ZERO, InputError, Table, integer, norm, num, parse_day
from .inputs import Line, Order, allocate


def portion(line: Line, quantity: int) -> Line:
    if quantity == line.quantity:
        return replace(line)
    return replace(line, quantity=quantity, discount=line.discount * D(quantity) / D(line.quantity))


def columns(t: Table, spec: dict, required=()):
    allowed = {norm(a) for aliases in spec.values() for a in aliases}
    unknown = [h for h in t.headers if h and norm(h) not in allowed]
    if unknown:
        raise InputError(f"{t.path}: unknown column(s): {', '.join(unknown)}")
    cols = {}
    for key, aliases in spec.items():
        cols[key] = t.require(aliases[0], *aliases) if key in required else t.find(*aliases)
    if cols.get("sku") is None and cols.get("line") is None:
        raise InputError(f"{t.path}: a sku or line column is required")
    return cols


def matching_lines(order: Order, remaining: List[int], sku: str, line: str, where: str) -> List[int]:
    if line:
        n = integer(line, where + " line", minimum=1)
        if n > len(order.lines):
            raise InputError(f"{where}: order {order.name} has no physical line {n}")
        if sku and order.lines[n - 1].sku != sku:
            raise InputError(f"{where}: SKU {sku!r} does not match line {n} of order {order.name}")
        return [n - 1]
    if not sku:
        raise InputError(f"{where}: specify sku or line")
    found = [i for i, l in enumerate(order.lines) if l.sku == sku]
    if not found:
        raise InputError(f"{where}: order {order.name} has no physical item with SKU {sku!r}")
    return found


def take(order: Order, remaining: List[int], sku: str, line: str, quantity: int, where: str):
    indices = matching_lines(order, remaining, sku, line, where)
    available = sum(remaining[i] for i in indices)
    if quantity > available:
        label = f"line {line}" if line else f"SKU {sku!r}"
        raise InputError(f"{where}: quantity {quantity} exceeds the {available} unassigned unit(s) "
                         f"of {label} in order {order.name}")
    out = []
    left = quantity
    for i in indices:
        n = min(left, remaining[i])
        if n:
            remaining[i] -= n
            left -= n
            out.append((i, n))
        if not left:
            break
    return out


def split_parcels(orders: List[Order], skipped: List[dict], warnings: List[str], path: str,
                  encoding="utf-8-sig", shipping_override=False, insurance_override=False) -> List[Order]:
    t = Table(path, encoding)
    c = columns(t, {
        "order": ("order", "Name", "Order name"),
        "parcel": ("parcel", "Parcel ID"),
        "sku": ("sku", "Lineitem sku"),
        "line": ("line",),
        "quantity": ("quantity",),
        "shipping": ("shipping",),
        "insurance": ("insurance",),
        "date": ("date",),
    }, required=("order", "parcel", "quantity"))

    by_name = {o.name: o for o in orders}
    skipped_names = {s["order"] for s in skipped}
    plans: Dict[str, dict] = {}

    for r in t.rows:
        name, parcel = r.get(c["order"]), r.get(c["parcel"])
        if not name or not parcel:
            raise InputError(f"{r.where}: order and parcel are required")
        if name not in by_name:
            if name in skipped_names:
                warnings.append(f"{r.where}: packing plan ignored because order {name} was skipped.")
                continue
            raise InputError(f"{r.where}: unknown order {name!r}")
        order = by_name[name]
        plan = plans.setdefault(name, {"remaining": [l.quantity for l in order.lines], "parcels": {}})
        p = plan["parcels"].setdefault(parcel, {
            "items": {}, "shipping": None, "insurance": None, "date": None,
        })
        quantity = integer(r.get(c["quantity"]), r.where + " quantity", minimum=1)
        for i, n in take(order, plan["remaining"], r.get(c["sku"]), r.get(c["line"]), quantity, r.where):
            p["items"][i] = p["items"].get(i, 0) + n
        for key in ("shipping", "insurance", "date"):
            raw = r.get(c[key])
            if not raw:
                continue
            value = parse_day(raw, r.where + " date") if key == "date" else num(raw, r.where + " " + key)
            if p[key] is not None and p[key] != value:
                raise InputError(f"{r.where}: conflicting {key} for order {name}, parcel {parcel}")
            p[key] = value

    result = []
    for order in orders:
        plan = plans.get(order.name)
        if plan is None:
            result.append(order)
            continue
        missing = [
            f"{order.lines[i].sku or order.lines[i].name or 'line ' + str(i + 1)} ({n})"
            for i, n in enumerate(plan["remaining"]) if n
        ]
        if missing:
            raise InputError(f"{path}: order {order.name}: unassigned units: {', '.join(missing)}; "
                             "assign every remaining physical unit to a parcel")
        parcels = list(plan["parcels"].items())
        contents = [[portion(order.lines[i], n) for i, n in sorted(p["items"].items())] for _, p in parcels]
        weights = []
        for lines in contents:
            weights.append(sum((max(ZERO, l.net) for l in lines), ZERO))
        if not sum(weights, ZERO):
            weights = [D(sum(l.quantity for l in lines)) for lines in contents]
        taxes = allocate(order.recorded_tax, weights)
        charges = {}
        for key in ("shipping", "insurance"):
            explicit = [p[key] is not None for _, p in parcels]
            if any(explicit) and not all(explicit):
                raise InputError(f"{path}: order {order.name}: specify {key} for every parcel or for none")
            if any(explicit):
                if key == "shipping" and shipping_override:
                    raise InputError(f"{path}: order {order.name}: --shipping conflicts with explicit parcel shipping")
                if key == "insurance" and insurance_override:
                    raise InputError(f"{path}: order {order.name}: --insurance conflicts with explicit parcel insurance")
                charges[key] = [p[key] for _, p in parcels]
            else:
                charges[key] = allocate(getattr(order, key), weights)

        for idx, (parcel, p) in enumerate(parcels):
            ws = list(order.warnings)
            ws.append("Split parcel calculated as a separate consignment. Do not artificially split orders "
                      "to obtain low-value duty or IOSS eligibility; confirm the shipment with your carrier.")
            child = replace(
                order, name=f"{order.name} / {parcel}", lines=contents[idx],
                shipping=charges["shipping"][idx], insurance=charges["insurance"][idx],
                recorded_tax=taxes[idx], warnings=ws,
                parent_order=order.name, parcel=parcel,
            )
            if p["date"] is not None:
                child.import_day = p["date"]
            result.append(child)

    names = set()
    for o in result:
        if o.name in names:
            raise InputError(f"{path}: parcel name conflicts with another order or parcel: {o.name!r}")
        names.add(o.name)
    return result


ORIGINAL_REFUND_WARNING = 'Order has a refund; estimate uses the original line items. Recalculate the actual parcel if contents changed.'

def remove_refunded_items(orders: List[Order], skipped: List[dict], warnings: List[str], path: str,
                          encoding='utf-8-sig') -> List[Order]:
    '''Remove units refunded or cancelled before dispatch.'''
    t = Table(path, encoding)
    c = columns(t, {
        'order': ('order', 'Name', 'Order name'),
        'sku': ('sku', 'Lineitem sku'),
        'line': ('line',),
        'quantity': ('quantity',),
        'shipping': ('shipping_refund',),
        'insurance': ('insurance_refund',),
    }, required=('order', 'quantity'))
    by_name = {o.name: o for o in orders}
    skipped_names = {s['order'] for s in skipped}
    plans = {}
    for r in t.rows:
        name = r.get(c['order'])
        if not name:
            raise InputError(f'{r.where}: order is required')
        if name not in by_name:
            if name in skipped_names:
                warnings.append(f'{r.where}: refund adjustment ignored because order {name} was skipped.')
                continue
            raise InputError(f'{r.where}: unknown order {name!r}')
        order = by_name[name]
        plan = plans.setdefault(name, {
            'remaining': [l.quantity for l in order.lines], 'shipping': ZERO, 'insurance': ZERO,
        })
        quantity = integer(r.get(c['quantity']), r.where + ' quantity', minimum=1)
        take(order, plan['remaining'], r.get(c['sku']), r.get(c['line']), quantity, r.where)
        for key in ('shipping', 'insurance'):
            raw = r.get(c[key])
            if raw:
                plan[key] += num(raw, r.where + ' ' + key + '_refund')
            if plan[key] > getattr(order, key):
                raise InputError(f'{r.where}: {key}_refund exceeds the {key} charge for order {name}')

    result = []
    for order in orders:
        plan = plans.get(order.name)
        if plan is None:
            result.append(order)
            continue
        total_units = sum(l.quantity for l in order.lines)
        removed = total_units - sum(plan['remaining'])
        remaining = [portion(l, n) for l, n in zip(order.lines, plan['remaining']) if n]
        if not remaining:
            skipped.append({'order': order.name, 'reason': 'no physical items remaining after refund'})
            continue
        original_value = sum((max(ZERO, l.net) for l in order.lines), ZERO)
        if original_value:
            ratio = sum((max(ZERO, l.net) for l in remaining), ZERO) / original_value
        else:
            ratio = D(total_units - removed) / D(total_units)
        ws = [w for w in order.warnings if w != ORIGINAL_REFUND_WARNING]
        ws.append(
            f'Removed {removed} refunded unit(s) before calculating this shipment. '
            'Recorded tax was reduced in proportion to the remaining goods value. '
            'Shipping and insurance remain unless refund amounts were supplied. '
            'This estimates goods not yet dispatched; it does not calculate repayment of import charges after a return.'
        )
        result.append(replace(
            order, lines=remaining, shipping=order.shipping - plan['shipping'],
            insurance=order.insurance - plan['insurance'],
            recorded_tax=order.recorded_tax * ratio, warnings=ws, removed_units=removed,
        ))
    return result
