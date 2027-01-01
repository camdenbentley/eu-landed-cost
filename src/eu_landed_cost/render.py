"""Render calculation reports and rate tables."""
from __future__ import annotations

import csv
import io
import json
from decimal import Decimal

from .calc import DISCLAIMER
from .common import plain


def json_text(obj) -> str:
    def default(x):
        if isinstance(x, Decimal):
            return float(x)
        raise TypeError(type(x).__name__)
    return json.dumps(obj, indent=2, ensure_ascii=False, default=default) + "\n"


def md(v) -> str:
    if v is None:
        return "unknown"
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def table(headers, rows) -> str:
    out = ["| " + " | ".join(md(h) for h in headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        out.append("| " + " | ".join(md(v) for v in r) + " |")
    return "\n".join(out) + "\n"


def csv_safe(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, str):
        stripped = v.lstrip()
        if stripped.startswith(("=", "+", "-", "@")) or v.startswith(("\t", "\r", "\n")):
            return "'" + v
    return v


def to_csv(rows, headers) -> str:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(headers)
    for r in rows:
        w.writerow([csv_safe(r.get(h)) for h in headers])
    return buf.getvalue()


ORDER_FIELDS = [
    "order", "date", "country", "country_name", "currency", "eur_per_currency_unit",
    "goods_eur", "customs_goods_eur", "shipping_eur", "insurance_eur", "units", "customs_items",
    "ioss_eligible", "ioss_used", "ioss_reason", "duty_regime", "duty_eur", "handling_fee_eur",
    "vat_base_eur", "vat_eur", "carrier_fee_eur", "import_charges_eur", "landed_cost_eur",
    "mode", "already_paid_vat_eur", "collect_at_checkout_eur",
    "collect_at_checkout_order_currency", "customer_at_delivery_eur", "status", "note", "warnings",
]


def render_report(report: dict, format: str, summary_only=False) -> str:
    if format == "json":
        if summary_only:
            report = {k: v for k, v in report.items() if k != "orders"}
        return json_text(report)
    if format == "csv":
        if summary_only:
            rows = [dict(country=k, **v) for k, v in report["summary"]["countries"].items()]
            headers = ["country"] + list(report["summary"]["total"].keys())
            rows.append(dict(country="TOTAL", **report["summary"]["total"]))
            return to_csv(rows, headers)
        rows = []
        for r in report["orders"]:
            d = dict(r)
            d["warnings"] = " | ".join(r["warnings"])
            rows.append(d)
        fields = list(ORDER_FIELDS)
        if any("parcel" in r for r in report["orders"]):
            fields[1:1] = ["parent_order", "parcel"]
        if any("refunded_units" in r for r in report["orders"]):
            fields.insert(fields.index("warnings"), "refunded_units")
        return to_csv(rows, fields)

    out = ["# EU landed cost estimate", "",
           f"All amounts in EUR unless noted. Rate data: {report['data_version']}.", ""]
    if not summary_only:
        if len(report["orders"]) == 1:
            r = report["orders"][0]
            def eur(v):
                return "unknown" if v is None else "€" + v
            pairs = [
                ("Destination", f"{r['country_name']} ({r['country']})"),
                ("Rules date", r["date"]),
                ("Goods", eur(r["goods_eur"])),
            ]
            if r["customs_goods_eur"] != r["goods_eur"]:
                pairs.append(("Declared customs value of goods", eur(r["customs_goods_eur"])))
            pairs.append(("Shipping", eur(r["shipping_eur"])))
            if r.get("refunded_units"):
                pairs.append(("Refunded units removed", str(r["refunded_units"])))
            if r["insurance_eur"] != "0.00":
                pairs.append(("Insurance", eur(r["insurance_eur"])))
            pairs += [
                ("Customs items", str(r["customs_items"])),
                ("IOSS eligible", ("yes" if r["ioss_eligible"] else "no") + f" ({r['ioss_reason']})"),
                ("Customs duty", eur(r["duty_eur"]) + f" ({r['duty_regime']})"),
                ("Union handling fee", eur(r["handling_fee_eur"])),
                ("VAT base", eur(r["vat_base_eur"])),
                ("VAT", eur(r["vat_eur"])),
            ]
            if r["carrier_fee_eur"] != "0.00":
                pairs.append(("Carrier fee", eur(r["carrier_fee_eur"])))
            pairs += [
                ("Total import charges", eur(r["import_charges_eur"])),
                ("Total landed cost", eur(r["landed_cost_eur"])),
            ]
            if r["already_paid_vat_eur"] != "0.00":
                pairs.append(("VAT already paid", eur(r["already_paid_vat_eur"])))
            collect = eur(r["collect_at_checkout_eur"])
            if r["currency"] != "EUR" and r["collect_at_checkout_order_currency"] is not None:
                collect += f" ({r['currency']} {r['collect_at_checkout_order_currency']})"
            pairs.append(("Collect at checkout", collect))
            if r["mode"] == "ddu":
                pairs.append(("Estimated charges at delivery", eur(r["customer_at_delivery_eur"])))
            out += [f"## Order {md(r['order'])}", "", table(["", "Amount / result"], pairs), r["note"], ""]
        else:
            out += ["## Orders", ""]
            if report["orders"]:
                out.append(table(
                    ["Order", "Country", "Goods", "Customs items", "IOSS eligible", "Duty", "Handling", "VAT", "Landed cost", "Collect now"],
                    [[r["order"], r["country"], r["goods_eur"], r["customs_items"], r["ioss_eligible"],
                      r["duty_eur"], r["handling_fee_eur"], r["vat_eur"], r["landed_cost_eur"],
                      r["collect_at_checkout_eur"]] for r in report["orders"]]))
            else:
                out += ["No EU orders to calculate.", ""]

        notes = []
        if len(report["orders"]) > 1:
            grouped_notes = {}
            for r in report["orders"]:
                grouped_notes.setdefault(r["note"], []).append(r["order"])
            for note, names in grouped_notes.items():
                notes.append(f"- **{md(', '.join(names))}**: {md(note)}")
        warnings = [f"- {md(w)}" for w in report["warnings"]]
        if len(report["orders"]) > 1:
            grouped = {}
            for r in report["orders"]:
                for w in r["warnings"]:
                    grouped.setdefault(w, []).append(r["order"])
            for w, names in grouped.items():
                warnings.append(f"- {md(', '.join(names))}: {md(w)}")
        else:
            for r in report["orders"]:
                warnings.extend(f"- {md(w)}" for w in r["warnings"])
        if notes:
            out += ["## DDP / DDU", ""] + notes + [""]
        if warnings:
            out += ["## Warnings", ""] + warnings + [""]

    if len(report["orders"]) != 1 or summary_only:
        out += ["## Summary by country", ""]
        rows = []
        s = report["summary"]
        for name, v in list(s["countries"].items()) + [("Total", s["total"])]:
            rows.append([name, v["orders"], v["incomplete_orders"], v["ioss_eligible_orders"],
                         v["goods_eur"], v["duty_eur"], v["handling_fee_eur"], v["vat_eur"],
                         v["landed_cost_eur"], v["collect_at_checkout_eur"]])
        out.append(table(["Country", "Orders", "Incomplete", "IOSS eligible", "Goods", "Duty",
                          "Handling", "VAT", "Landed cost", "Collect now"], rows))
        if s["total"]["incomplete_orders"]:
            out += ["Incomplete orders are excluded from summary amounts and completed-order counts.", ""]
    if not summary_only and any(r.get("parcel") for r in report["orders"]):
        out += ["Split orders are listed and counted as separate parcels in the summary.", ""]
    if report["skipped"]:
        counts = {}
        for s in report["skipped"]:
            reason = s["reason"]
            if reason.startswith("non-EU destination"):
                reason = "non-EU destination"
            counts[reason] = counts.get(reason, 0) + 1
        out += ["Skipped orders: " + ", ".join(f"{v} {k}" for k, v in counts.items()) + ".", ""]
    out.append(DISCLAIMER)
    return "\n".join(out).replace("\n\n\n", "\n\n").rstrip() + "\n"


CHECKOUT_FIELDS = ["country", "country_name", "min_goods", "max_goods", "currency", "vat_percent",
                   "categories", "ioss_eligible", "duty_regime", "duty_eur", "handling_fee_eur",
                   "vat_eur", "collect_eur", "collect", "status"]


def render_checkout(report, format) -> str:
    if format == "json":
        return json_text(report)
    rows = report["rows"]
    if format == "csv":
        return to_csv(rows, CHECKOUT_FIELDS)
    cur = report["currency"]
    out = [
        "# Checkout price-band estimates", "",
        f"Rules date: {report['date']}. Shipping: {cur} {report['shipping']}. "
        f"Each band is calculated at its upper limit. Mode: {report['mode'].upper()}.", "",
        table(["Country", f"Goods ({cur})", "VAT rate", "IOSS eligible", "Duty €", "Handling €", "VAT €",
               "Collect €", f"Collect {cur}"],
              [[r["country"], f"{r['min_goods']}–{r['max_goods']}",
                plain(r["vat_percent"]) + "%", r["ioss_eligible"], r["duty_eur"],
                r["handling_fee_eur"], r["vat_eur"], r["collect_eur"], r["collect"]] for r in rows]),
    ]
    if report["warnings"]:
        out += ["## Warnings", ""] + [f"- {md(w)}" for w in report["warnings"]] + [""]
    out += ["Add these amounts to your normal shipping charge only if you want the customer to prepay import charges. "
            "Orders outside these price bands need separate handling.", "", DISCLAIMER]
    return "\n".join(out) + "\n"


def render_rates(data, format, export=False) -> str:
    if export or format == "json":
        return json_text(data)
    if format == "csv":
        rows = []
        for code, c in sorted(data["countries"].items()):
            rows.append({
                "country": code, "name": c["name"], "standard_vat": plain(c["standard_vat"]),
                "reduced_vat": ";".join(plain(x) for x in c["reduced_vat"]),
                "verified_on": c["verified_on"],
                "sources": " ".join(data["sources"][s]["url"] for s in c["sources"]),
            })
        return to_csv(rows, ["country", "name", "standard_vat", "reduced_vat", "verified_on", "sources"])
    out = [f"# EU rates and customs rules", "",
           f"Data version: {data['data_version']}. Last verified: {data['verified_on']}.", "",
           "## VAT rates", "",
           table(["Code", "Country", "Standard VAT", "Reduced / super-reduced VAT", "Sources"],
                 [[code, c["name"], plain(c["standard_vat"]) + "%",
                   ", ".join(plain(x) + "%" for x in c["reduced_vat"]) or "—",
                   ", ".join(c["sources"])] for code, c in sorted(data["countries"].items())]),
           "Reduced rates are informational; calculations use the standard rate unless a product specifies otherwise.", "",
           "## Customs rules", "",
           f"IOSS: consumer imports with an intrinsic goods value of up to €{plain(data['ioss']['threshold_eur'])}, "
           "excluding excise goods.", "",
           table(["From", "Until (exclusive)", "Goods value threshold", "Low-value duty", "Handling fee per customs item", "Sources"],
                 [[p["from"], p["until"] or "open", "€" + plain(p["low_value_threshold_eur"]),
                   {"exempt": "exempt", "normal": "normal tariff",
                    "flat": "€" + plain(p["flat_duty_eur"]) + " per customs item"}[p["low_value_mode"]],
                   "€" + plain(p["handling_fee_eur"]), ", ".join(p["sources"])] for p in data["periods"]]),
           "Above the threshold, duty is a percentage of the customs value using user-supplied tariff rates.", ""]
    if data["tariffs"]:
        out += ["## User tariffs", "",
                table(["HS prefix", "Origin", "Duty rate", "Source"],
                      [[t["hs_code"], t.get("origin", "*"), plain(t["duty_rate"]) + "%", t.get("source", "")]
                       for t in data["tariffs"]])]
    out += ["## Sources", ""]
    for k, s in data["sources"].items():
        out.append(f"- **{k}**: {s['title']} — {s['url']}")
    out += ["", DISCLAIMER]
    return "\n".join(out) + "\n"
