"""Command-line interface."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date

from . import __version__
from .calc import DISCLAIMER, Options, build_exchange, calculate, summarize
from .checkout import checkout_rows
from .common import ZERO, InputError, country, currency, hs_code, integer, num, origin_code, parse_day, percent
from .inputs import Line, Order, Product, load_orders, load_products
from .rates import load_rates
from .render import render_checkout, render_rates, render_report

COMMANDS = {"calc", "rates", "checkout-table"}


def common(p, calculations=True):
    p.add_argument("--format", choices=["markdown", "md", "csv", "json"], default="markdown",
                   help="output format (default: markdown)")
    p.add_argument("-o", "--output", metavar="FILE", help="write output to FILE instead of standard output")
    p.add_argument("--rates-file", metavar="FILE", help="JSON file merged over the bundled rates and rules")
    if calculations:
        p.add_argument("--date", metavar="YYYY-MM-DD", help="date of import; determines the rules used (default: today)")
        p.add_argument("--currency", metavar="CODE", help="currency of input amounts; quick and checkout modes default to EUR")
        p.add_argument("--eur-rate", action="append", metavar="[CODE=]RATE",
                       help="EUR per one unit of input currency, e.g. USD=0.90; repeat for multiple currencies")
        p.add_argument("--exchange-file", metavar="FILE", help='JSON exchange rates, e.g. {"USD": "0.90"}, in EUR per unit')
        p.add_argument("--mode", choices=["ddp", "ddu"], default="ddp",
                       help="ddp: collect import charges at checkout (default); ddu: customer pays at import")
        p.add_argument("--ioss", action="store_true", help="you are registered for IOSS; use it for eligible orders")
        p.add_argument("--absorb-customs", action="store_true",
                       help="DDP only: absorb duty and handling fees and collect only VAT")
        p.add_argument("--default-duty-rate", metavar="PERCENT",
                       help="fallback percentage duty when no product or HS tariff rate exists, e.g. 12")
        p.add_argument("--carrier-fee", default="0", metavar="EUR", help="additional carrier clearance fee per order in EUR (no VAT added)")
        p.add_argument("--duty-excludes-shipping", action="store_true",
                       help="calculate percentage duty on goods only; VAT still includes shipping")
        p.add_argument("--strict", action="store_true", help="write the report, then exit with status 3 if any estimate is incomplete")


def parser():
    ap = argparse.ArgumentParser(
        prog="eu-landed-cost",
        description="Offline estimates of EU import VAT and customs duty for merchants shipping from outside the EU.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    c = sub.add_parser("calc", help="calculate Shopify orders or a single quick order",
                       description="Calculate estimates from Shopify order CSV exports or a single order.")
    c.add_argument("orders", nargs="*", metavar="ORDERS.csv", help="Shopify orders export; use - for standard input")
    c.add_argument("--products", metavar="FILE", help="SKU customs data CSV")
    c.add_argument("--tariff-file", action="append", default=[], metavar="FILE",
                   help="import HS tariff rates from CSV, TSV or XLSX; repeat to combine files")
    c.add_argument("--refunds", metavar="FILE", help="CSV of item quantities refunded or cancelled before dispatch")
    c.add_argument("--parcels", metavar="FILE", help="CSV packing plan assigning order items to separate parcels")
    c.add_argument("--country", help="quick order: EU destination code or name")
    c.add_argument("--value", help="quick order: total goods value, after discounts")
    c.add_argument("--items", help="quick order: number of distinct customs items/categories (default: 1)")
    c.add_argument("--shipping", help="quick order shipping; also overrides shipping if used with CSV")
    c.add_argument("--insurance", default="0", help="insurance per order, in the order currency")
    c.add_argument("--hs-code", help="quick order: HS code (requires --items 1)")
    c.add_argument("--origin", help="quick order: two-letter country of origin")
    c.add_argument("--excise", action="store_true", help="quick order contains excise goods")
    c.add_argument("--b2b", action="store_true", help="treat orders as business-to-business (not IOSS eligible)")
    c.add_argument("--declaration", choices=["H7", "H6", "H1"], default="H7",
                   help="customs declaration grouping: H7 = 6 digits (default), H6 = 8, H1 = 10")
    c.add_argument("--prices-include-vat", action="store_true", help="goods and shipping prices already include destination VAT")
    c.add_argument("--deduct-recorded-tax", action="store_true", help="deduct tax recorded in Shopify's Taxes column from the amount to collect")
    c.add_argument("--use-order-date", action="store_true", help="use each order's creation date instead of today's import date")
    c.add_argument("--summary", action="store_true", help="output only the country summary")
    c.add_argument("--encoding", default="utf-8-sig", help="CSV text encoding (default: utf-8-sig)")
    common(c)

    r = sub.add_parser("rates", help="show VAT rates, customs rules and sources",
                       description="Show VAT rates, customs rules and sources. CSV output contains the country VAT table.")
    r.add_argument("--export", action="store_true", help="export the complete effective rules as JSON, suitable for editing")
    common(r, calculations=False)

    t = sub.add_parser("checkout-table", help="generate per-country price bands for checkout settings",
                       description="Generate per-country price-band estimates. Goods price bands are net of VAT.")
    t.add_argument("--bands", default="25,50,100,150,250,500", help="comma-separated upper limits of goods value bands")
    t.add_argument("--countries", help="comma-separated EU countries (default: all 27)")
    t.add_argument("--shipping", default="0", help="shipping charge per order (default: 0)")
    t.add_argument("--items", default="1", help="number of distinct customs items to assume (default: 1)")
    t.add_argument("--duty-rate", metavar="PERCENT", help="duty percentage for consignments subject to normal tariffs")
    t.add_argument("--hs-code", help="look up a tariff from --rates-file or --tariff-file")
    t.add_argument("--tariff-file", action="append", default=[], metavar="FILE",
                   help="import HS tariff rates from CSV, TSV or XLSX; repeat to combine files")
    t.add_argument("--origin", help="two-letter country of origin for tariff lookup")
    common(t)
    return ap


def apply_generic(exchange, currencies):
    """Apply a bare command-line rate to the single foreign currency of the orders."""
    if exchange.generic is None:
        return
    if len(currencies) > 1:
        raise InputError(
            "a bare --eur-rate cannot cover multiple currencies (" + ", ".join(currencies) +
            "); use --eur-rate CODE=RATE for each currency or --exchange-file")
    if currencies:
        exchange.rates[currencies[0]] = exchange.generic
        exchange.generic_currency = currencies[0]


def protect_output(output, inputs):
    if not output:
        return
    for p in inputs:
        if not p or p == "-":
            continue
        same = os.path.realpath(output) == os.path.realpath(p)
        if not same and os.path.exists(output) and os.path.exists(p):
            try:
                same = os.path.samefile(output, p)
            except OSError:
                same = False
        if same:
            raise InputError(f"refusing to overwrite input file {p}")


def main(argv=None):
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] not in COMMANDS and args_list[0] not in ("-h", "--help", "--version"):
        args_list.insert(0, "calc")
    ap = parser()
    a = ap.parse_args(args_list)
    format = "markdown" if a.format == "md" else a.format
    try:
        data = load_rates(a.rates_file)
        inputs = [a.rates_file]
        incomplete = False
        if a.command == "rates":
            text = render_rates(data, format, a.export)
        else:
            if a.absorb_customs and a.mode != "ddp":
                raise InputError("--absorb-customs can only be used with --mode ddp")
            if a.command == "calc" and a.use_order_date and a.date:
                raise InputError("use either --date or --use-order-date, not both")
            options = Options(
                day=parse_day(a.date, "--date") if a.date else date.today(),
                mode=a.mode, ioss=a.ioss, absorb_customs=a.absorb_customs,
                default_duty_rate=percent(a.default_duty_rate, "--default-duty-rate") if a.default_duty_rate is not None else None,
                duty_excludes_shipping=a.duty_excludes_shipping,
                carrier_fee=num(a.carrier_fee, "--carrier-fee"),
            )
            cur = currency(a.currency, "--currency") if a.currency else None
            inputs.append(a.exchange_file)
            tariff_warnings = []
            if a.tariff_file:
                from .tariffs import TariffBook, load_tariffs
                stdin_count = a.tariff_file.count("-") + (getattr(a, "orders", []) or []).count("-")
                if stdin_count > 1:
                    raise InputError("standard input can only be read once")
                entries, tariff_warnings = load_tariffs(a.tariff_file, getattr(a, "encoding", "utf-8-sig"))
                data["_tariff_book"] = TariffBook(entries)
                inputs.extend(a.tariff_file)

            if a.command == "checkout-table":
                cur = cur or "EUR"
                checkout_exchange = build_exchange(a.eur_rate, a.exchange_file)
                apply_generic(checkout_exchange, [cur] if cur != "EUR" else [])
                categories = integer(a.items, "--items", minimum=1, maximum=100)
                rows, warnings = checkout_rows(
                    data, checkout_exchange, cur,
                    [b.strip() for b in a.bands.split(",")],
                    shipping=num(a.shipping, "--shipping"), categories=categories,
                    countries=[c.strip() for c in a.countries.split(",")] if a.countries else None,
                    options=options,
                    hs=hs_code(a.hs_code, "--hs-code") if a.hs_code else "",
                    origin=origin_code(a.origin, "--origin") if a.origin else "",
                    products_duty=percent(a.duty_rate, "--duty-rate") if a.duty_rate is not None else None,
                )
                warnings = tariff_warnings + warnings
                incomplete = any(r["status"] != "ok" for r in rows)
                text = render_checkout({
                    "date": options.day.isoformat(), "data_version": data["data_version"],
                    "currency": cur, "shipping": format_money(num(a.shipping, "--shipping")),
                    "mode": a.mode, "rows": rows, "warnings": warnings, "disclaimer": DISCLAIMER,
                }, format)
            else:
                inputs += list(a.orders) + [a.products]
                options.use_order_date = a.use_order_date
                options.declaration = a.declaration
                options.prices_include_vat = a.prices_include_vat
                options.deduct_recorded_tax = a.deduct_recorded_tax
                products = load_products(a.products, data, a.encoding) if a.products else {}
                skipped, warnings = [], []
                insurance = num(a.insurance, "--insurance")
                if a.orders:
                    if a.country is not None or a.value is not None or a.items is not None or a.hs_code or a.origin or a.excise:
                        raise InputError("use either an orders CSV or quick-order options --country and --value")
                    if a.orders.count("-") > 1:
                        raise InputError("standard input can only be read once")
                    orders, skipped, warnings = load_orders(a.orders, data, cur, a.encoding)
                    for order in orders:
                        order.insurance = insurance
                        if a.shipping is not None:
                            order.shipping = num(a.shipping, "--shipping")
                    if a.refunds:
                        from .adjustments import remove_refunded_items
                        stdin = a.orders + a.tariff_file + [p for p in (a.parcels, a.refunds) if p]
                        if stdin.count("-") > 1:
                            raise InputError("standard input can only be read once")
                        inputs.append(a.refunds)
                        orders = remove_refunded_items(orders, skipped, warnings, a.refunds, a.encoding)
                    if a.parcels:
                        from .adjustments import split_parcels
                        if a.parcels == "-" and ("-" in a.orders or "-" in a.tariff_file):
                            raise InputError("standard input can only be read once")
                        inputs.append(a.parcels)
                        orders = split_parcels(orders, skipped, warnings, a.parcels, a.encoding,
                                               shipping_override=a.shipping is not None,
                                               insurance_override=insurance != ZERO)
                else:
                    if a.country is None or a.value is None:
                        raise InputError("provide a Shopify orders CSV, or --country DE --value 89 for a quick order")
                    if a.products:
                        raise InputError("--products is used with an orders CSV")
                    if a.parcels:
                        raise InputError("--parcels is used with an orders CSV")
                    if a.refunds:
                        raise InputError("--refunds is used with an orders CSV")
                    if a.use_order_date:
                        raise InputError("--use-order-date requires an orders CSV")
                    dest = country(a.country, data)
                    if not dest:
                        raise InputError(f"{a.country!r} is not an EU member state")
                    count = integer(a.items if a.items is not None else "1", "--items", minimum=1, maximum=1000)
                    if a.hs_code and count != 1:
                        raise InputError("--hs-code with a quick order requires --items 1; use a CSV for multiple tariff categories")
                    value = num(a.value, "--value")
                    origin = origin_code(a.origin, "--origin") if a.origin else ""
                    lines = []
                    for i in range(count):
                        sku = f"QUICK-{i + 1}"
                        lines.append(Line(sku, f"Quick order category {i + 1}", 1, value if i == 0 else ZERO))
                        if a.hs_code or a.origin:
                            products[sku] = Product(sku=sku, hs_code=hs_code(a.hs_code or "", "--hs-code"), origin=origin)
                    orders = [Order(name="quick", country=dest, currency=cur or "EUR", lines=lines,
                                    shipping=num(a.shipping or "0", "--shipping"), insurance=insurance,
                                    excise=a.excise)]

                exchange = build_exchange(a.eur_rate, a.exchange_file)
                needed = sorted({order.currency for order in orders if order.currency != "EUR"})
                apply_generic(exchange, needed)
                results = []
                for order in orders:
                    if a.b2b:
                        order.b2b = True
                    result = calculate(order, data, exchange, products, options)
                    if order.removed_units:
                        result["refunded_units"] = order.removed_units
                    if order.parcel:
                        result["parent_order"] = order.parent_order
                        result["parcel"] = order.parcel
                    if not a.orders:
                        result["units"] = 1
                        result["warnings"] = [w for w in result["warnings"] if not w.startswith("Some items have no HS code")]
                    results.append(result)
                warnings = tariff_warnings + warnings
                incomplete = any(r["status"] != "ok" for r in results)
                report = {
                    "data_version": data["data_version"], "orders": results,
                    "summary": summarize(results), "skipped": skipped,
                    "warnings": warnings, "disclaimer": DISCLAIMER,
                }
                text = render_report(report, format, a.summary)
                if format == "csv":
                    # CSV cannot carry a footer without breaking spreadsheet imports.
                    for w in warnings:
                        print(f"warning: {w}", file=sys.stderr)
                if incomplete:
                    print("warning: some estimates are incomplete because duty rates are missing; see the report.", file=sys.stderr)

        protect_output(a.output, inputs)
        if a.output:
            try:
                with open(a.output, "w", encoding="utf-8", newline="") as f:
                    f.write(text)
            except OSError as e:
                raise InputError(f"{a.output}: cannot write file: {e}")
        else:
            sys.stdout.write(text)
        if a.command != "rates" and a.strict and incomplete:
            return 3
        return 0
    except InputError as e:
        print(f"eu-landed-cost: error: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, "w")
        finally:
            return 0


def format_money(x):
    from .common import fmt
    return fmt(x)
