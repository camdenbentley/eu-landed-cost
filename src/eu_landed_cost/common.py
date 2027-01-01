"""Shared parsing and validation helpers."""
from __future__ import annotations

import csv
import io
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import List, Optional

D = Decimal
ZERO = D("0")


class InputError(ValueError):
    """Invalid user input."""


def num(value, where: str, minimum=ZERO, maximum=D("1000000000")) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise InputError(f"{where}: expected a number, got {value!r}")
    raw = str(value).strip()
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", raw):
        raise InputError(f"{where}: invalid number {value!r}; use a decimal point and no thousands separators")
    try:
        x = D(raw)
    except InvalidOperation:
        raise InputError(f"{where}: invalid number {value!r}")
    if not x.is_finite() or x < minimum or x > maximum:
        raise InputError(f"{where}: value {raw} is outside the allowed range ({minimum} to {maximum})")
    return x


def percent(value, where: str) -> Decimal:
    if isinstance(value, str) and value.strip().endswith("%"):
        value = value.strip()[:-1].strip()
    return num(value, where, maximum=D("1000"))


def integer(value, where: str, minimum: int = 0, maximum: int = 1000000) -> int:
    x = num(value, where, minimum=D(minimum), maximum=D(maximum))
    if x != x.to_integral_value():
        raise InputError(f"{where}: expected a whole number, got {value!r}")
    return int(x)


def boolean(value, where: str, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    v = str(value or "").strip().lower()
    if not v:
        return default
    if v in {"true", "yes", "y", "1"}:
        return True
    if v in {"false", "no", "n", "0"}:
        return False
    raise InputError(f"{where}: expected true or false, got {value!r}")


def parse_day(value, where: str = "date") -> date:
    v = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise InputError(f"{where}: expected YYYY-MM-DD, got {value!r}")
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise InputError(f"{where}: invalid date {value!r}")


def currency(value, where: str = "currency") -> str:
    v = str(value or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", v):
        raise InputError(f"{where}: expected a three-letter currency code, got {value!r}")
    return v


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def country(value: str, data: dict):
    """Return an EU country code, or None for a non-EU destination."""
    v = str(value or "").strip()
    if not v:
        return None
    up = v.upper()
    if up == "GR":
        up = "EL"
    if up in data["countries"]:
        return up
    aliases = {
        "czech republic": "CZ", "hellas": "EL", "holland": "NL",
        "the netherlands": "NL", "slovak republic": "SK",
    }
    for code, c in data["countries"].items():
        if v.casefold() == c["name"].casefold():
            return code
    return aliases.get(v.casefold())


def origin_code(value: str, where: str) -> str:
    v = value.strip().upper()
    if not v:
        return ""
    if not re.fullmatch(r"[A-Z]{2}", v):
        raise InputError(f"{where}: country of origin must be a two-letter code, got {value!r}")
    return "EL" if v == "GR" else v


def hs_code(value, where: str) -> str:
    v = str(value).strip()
    if not v:
        return ""
    cleaned = re.sub(r"[ .]", "", v)
    if not re.fullmatch(r"\d{4}|\d{6}|\d{8}|\d{10}", cleaned):
        raise InputError(f"{where}: HS code must contain 4, 6, 8 or 10 digits, got {value!r}")
    return cleaned


def q(x: Decimal) -> Decimal:
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def fmt(x: Decimal) -> str:
    return format(q(x), ".2f")


def plain(x) -> str:
    return format(D(str(x)).normalize(), "f")


def read_text(path: str, encoding: str = "utf-8-sig") -> str:
    try:
        if path == "-":
            return sys.stdin.buffer.read().decode(encoding)
        with open(path, "r", encoding=encoding, newline="") as f:
            return f.read()
    except (OSError, UnicodeError, LookupError) as e:
        raise InputError(f"{path}: cannot read file: {e}")


class Table:
    def __init__(self, path: str, encoding: str = "utf-8-sig"):
        self.path = path
        text = read_text(path, encoding)
        if text.startswith("\ufeff"):
            text = text[1:]
        if not text.strip():
            raise InputError(f"{path}: file is empty")
        first = text.splitlines()[0]
        delimiter = ";" if first.count(";") > first.count(",") else ","
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        self.rows: List[Row] = []
        try:
            header = next(reader)
            self.headers = [h.strip() for h in header]
            index = {}
            for i, h in enumerate(self.headers):
                key = norm(h)
                if key:
                    if key in index:
                        raise InputError(f"{path}: duplicate column {h!r}")
                    index[key] = i
            self.index = index
            for values in reader:
                if not values or not any(v.strip() for v in values):
                    continue
                if len(values) > len(self.headers) and any(v.strip() for v in values[len(self.headers):]):
                    raise InputError(f"{path}: line {reader.line_num}: more fields than the header")
                values = values + [""] * (len(self.headers) - len(values))
                self.rows.append(Row(self, values, f"{path}: line {reader.line_num}"))
        except csv.Error as e:
            raise InputError(f"{path}: line {reader.line_num}: invalid CSV: {e}")

    def find(self, *aliases) -> Optional[int]:
        found = [self.index[norm(a)] for a in aliases if norm(a) in self.index]
        return found[0] if found else None

    def require(self, label: str, *aliases) -> int:
        i = self.find(*(aliases or (label,)))
        if i is None:
            raise InputError(f"{self.path}: missing required column {label!r}")
        return i


class Row:
    def __init__(self, table: Table, values: List[str], where: str):
        self.table = table
        self.values = values
        self.where = where

    def get(self, col: Optional[int]) -> str:
        if col is None:
            return ""
        return self.values[col].strip()
