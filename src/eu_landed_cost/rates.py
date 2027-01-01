"""Load, validate and override the bundled, versioned rules."""
from __future__ import annotations

import copy
import json
from datetime import date
from importlib import resources

from .common import D, InputError, hs_code, num, origin_code, parse_day, percent



def bundled() -> dict:
    text = resources.files("eu_landed_cost").joinpath("data/rates.json").read_text(encoding="utf-8")
    return json.loads(text, parse_float=D)


def load_json(path: str):
    from .common import read_text

    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise InputError(f"{path}: duplicate JSON key {k!r}")
            out[k] = v
        return out

    try:
        return json.loads(read_text(path), parse_float=D, object_pairs_hook=pairs)
    except json.JSONDecodeError as e:
        raise InputError(f"{path}: invalid JSON: {e}")


def merge(base, override, path=""):
    if isinstance(base, dict) and isinstance(override, dict):
        out = dict(base)
        for k, v in override.items():
            where = f"{path}.{k}" if path else k
            if k in base:
                out[k] = merge(base[k], v, where)
            elif path == "sources":
                out[k] = copy.deepcopy(v)
            else:
                raise InputError(f"rates override: unknown field {where!r}")
        return out
    return copy.deepcopy(override)


def load_rates(path=None) -> dict:
    data = bundled()
    if path:
        override = load_json(path)
        if not isinstance(override, dict):
            raise InputError(f"{path}: rates override must be a JSON object")
        cs_check = override.get("countries", {})
        if not isinstance(cs_check, dict):
            raise InputError(f"{path}: countries must be an object")
        if any(not isinstance(c, dict) for c in cs_check.values()):
            raise InputError(f"{path}: each country override must be an object")
        for key in ("sources", "ioss"):
            if key in override and not isinstance(override[key], dict):
                raise InputError(f"{path}: {key} must be an object")
        # Greece is commonly written GR; stored as EL.
        cs = override.get("countries")
        if isinstance(cs, dict) and "GR" in cs:
            if "EL" in cs:
                raise InputError(f"{path}: use either GR or EL, not both")
            cs["EL"] = cs.pop("GR")
        data = merge(data, override)
        # Mark overridden country rates so the output does not attribute them to the EU.
        if isinstance(cs, dict):
            for code, c in cs.items():
                if isinstance(c, dict) and ("standard_vat" in c or "reduced_vat" in c):
                    if "sources" not in c:
                        data["countries"][code]["sources"] = ["user_override"]
                    if "verified_on" not in c:
                        data["countries"][code]["verified_on"] = "user override"
        data.setdefault("sources", {})
        if any("user_override" in c.get("sources", []) for c in data["countries"].values()
               if isinstance(c, dict) and isinstance(c.get("sources", []), list)):
            data["sources"].setdefault("user_override", {"title": "User-supplied override", "url": path})
    validate(data)
    return data


def expect(obj, keys, where):
    if not isinstance(obj, dict):
        raise InputError(f"rates: {where} must be an object")
    missing = set(keys) - set(obj)
    extra = set(obj) - set(keys)
    if missing or extra:
        raise InputError(f"rates: {where}: missing fields {sorted(missing)}, unknown fields {sorted(extra)}")


def validate(data: dict) -> None:
    if data.get("schema_version") != 1:
        raise InputError("rates: unsupported schema_version (expected 1)")
    if not isinstance(data.get("data_version"), str) or not data["data_version"]:
        raise InputError("rates: data_version must be a non-empty string")
    parse_day(data["verified_on"], "rates verified_on")
    sources = data["sources"]
    if not isinstance(sources, dict):
        raise InputError("rates: sources must be an object")
    for k, s in sources.items():
        expect(s, ["title", "url"], f"sources.{k}")
        if not isinstance(s["title"], str) or not isinstance(s["url"], str):
            raise InputError(f"rates: sources.{k} must contain text")

    def check_sources(obj, where):
        if not isinstance(obj["sources"], list) or not obj["sources"]:
            raise InputError(f"rates: {where}.sources must be a non-empty list")
        for s in obj["sources"]:
            if not isinstance(s, str) or s not in sources:
                raise InputError(f"rates: {where} refers to unknown source {s!r}")

    io = data["ioss"]
    expect(io, ["from", "threshold_eur", "planned_change", "sources"], "ioss")
    parse_day(io["from"], "rates ioss.from")
    parse_day(io["planned_change"], "rates ioss.planned_change")
    num(io["threshold_eur"], "rates ioss.threshold_eur")
    check_sources(io, "ioss")

    periods = data["periods"]
    if not isinstance(periods, list) or not periods:
        raise InputError("rates: periods must be a non-empty list")
    previous_end = None
    for i, p in enumerate(periods):
        w = f"periods[{i}]"
        expect(p, ["from", "until", "name", "low_value_threshold_eur", "low_value_mode",
                   "flat_duty_eur", "handling_fee_eur", "sources"], w)
        start = parse_day(p["from"], w + ".from")
        end = parse_day(p["until"], w + ".until") if p["until"] is not None else None
        if end is not None and end <= start:
            raise InputError(f"rates: {w}: until must be after from")
        if i and (previous_end is None or start < previous_end):
            raise InputError(f"rates: {w}: periods overlap or are out of order")
        previous_end = end
        if p["low_value_mode"] not in ("exempt", "flat", "normal"):
            raise InputError(f"rates: {w}: low_value_mode must be exempt, flat or normal")
        if not isinstance(p["name"], str):
            raise InputError(f"rates: {w}.name must be text")
        for k in ("low_value_threshold_eur", "flat_duty_eur", "handling_fee_eur"):
            num(p[k], f"rates {w}.{k}")
        check_sources(p, w)

    if not isinstance(data["countries"], dict):
        raise InputError("rates: countries must be an object")
    for code, c in data["countries"].items():
        w = f"countries.{code}"
        expect(c, ["name", "standard_vat", "reduced_vat", "verified_on", "sources"], w)
        if not isinstance(c["name"], str):
            raise InputError(f"rates: {w}.name must be text")
        if num(c["standard_vat"], w + ".standard_vat") > 100:
            raise InputError(f"rates: {w}.standard_vat cannot exceed 100")
        if not isinstance(c["reduced_vat"], list):
            raise InputError(f"rates: {w}.reduced_vat must be a list")
        for r in c["reduced_vat"]:
            if num(r, w + ".reduced_vat") > 100:
                raise InputError(f"rates: {w}.reduced_vat cannot exceed 100")
        if not isinstance(c["verified_on"], str):
            raise InputError(f"rates: {w}.verified_on must be text")
        check_sources(c, w)

    tariffs = data["tariffs"]
    if not isinstance(tariffs, list):
        raise InputError("rates: tariffs must be a list")
    seen = set()
    for i, t in enumerate(tariffs):
        w = f"tariffs[{i}]"
        if not isinstance(t, dict):
            raise InputError(f"rates: {w} must be an object")
        if set(t) - {"hs_code", "origin", "duty_rate", "source"} or not {"hs_code", "duty_rate"} <= set(t):
            raise InputError(f"rates: {w} needs hs_code and duty_rate; optional fields are origin and source")
        hs = hs_code(t["hs_code"], w)
        if not hs:
            raise InputError(f"rates: {w}: empty hs_code")
        origin = t.get("origin", "*")
        if not isinstance(origin, str):
            raise InputError(f"rates: {w}.origin must be text")
        if origin != "*":
            origin = origin_code(origin, w)
            if not origin:
                raise InputError(f"rates: {w}: empty origin; use * for any origin")
        percent(t["duty_rate"], w + ".duty_rate")
        if not isinstance(t.get("source", ""), str):
            raise InputError(f"rates: {w}.source must be text")
        key = (hs, origin)
        if key in seen:
            raise InputError(f"rates: duplicate tariff for {hs} / {origin}")
        seen.add(key)


def period_for(data: dict, day: date) -> dict:
    for p in data["periods"]:
        if parse_day(p["from"]) <= day and (p["until"] is None or day < parse_day(p["until"])):
            return p
    raise InputError(f"no customs rules available for {day.isoformat()}; earliest supported date is {data['periods'][0]['from']}")


def tariff_for(data: dict, hs: str, origin: str):
    best = None
    best_key = None
    if not hs:
        return None
    for t in data["tariffs"]:
        code = hs_code(t["hs_code"], "tariff")
        o = t.get("origin", "*")
        if o != "*":
            o = origin_code(o, "tariff")
        if hs.startswith(code) and (o == "*" or o == origin):
            key = (len(code), o != "*")
            if best_key is None or key > best_key:
                best, best_key = t, key
    return None if best is None else percent(best["duty_rate"], "tariff duty_rate")


def resolve_tariff(data: dict, hs: str, origin: str, day=None):
    """Return (rate, unsupported reason), respecting the most specific imported or manual tariff."""
    book = data.get("_tariff_book")
    if book is None:
        return tariff_for(data, hs, origin), None
    if not hs:
        return None, None
    imported = book.lookup(hs, origin, day)
    manual = None
    manual_key = None
    for t in data["tariffs"]:
        code = hs_code(t["hs_code"], "tariff")
        o = t.get("origin", "*")
        if o != "*":
            o = origin_code(o, "tariff")
        if hs.startswith(code) and (o == "*" or o == origin):
            key = (len(code), o != "*")
            if manual_key is None or key > manual_key:
                manual, manual_key = t, key
    if imported is not None:
        imported_key = (len(imported["hs_code"]), imported["origin"] != "*")
        if manual is None or imported_key > manual_key:
            if imported.get("unsupported"):
                return None, (
                    f"Tariff for HS {hs} at {imported['source']} has {imported['unsupported']}; "
                    "set a product duty_rate or a manual tariff override."
                )
            return D(str(imported["duty_rate"])), None
    if manual is not None:
        return percent(manual["duty_rate"], "tariff duty_rate"), None
    return None, None
