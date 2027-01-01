"""Import user-supplied tariff tables from CSV, TSV or Excel workbooks."""
from __future__ import annotations

import csv
import io
import os
import posixpath
import re
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal
from xml.etree import ElementTree as ET

from .common import InputError, hs_code, norm, origin_code, percent, plain, read_text

LIMIT = 100 * 1024 * 1024

ALIASES = {
    "hs": ("hs_code", "HS", "Goods code", "Goods Code", "Commodity code", "TARIC code", "Taric code",
           "goods_code", "Product code", "CN code", "Code"),
    "duty": ("duty_rate", "Duty", "Duty rate", "Duty expression", "Import duty", "Third country duty",
             "Tariff", "Tariff rate", "Duty rate (%)"),
    "origin": ("origin", "country_of_origin", "Origin country", "Country of origin", "Geographical area",
               "Origin / destination", "Geographical area code", "Origin code"),
    "from": ("valid_from", "Start date", "Validity start date", "Measure start date", "Start of validity",
             "Valid from", "Date start"),
    "to": ("valid_to", "End date", "Validity end date", "Measure end date", "End of validity",
           "Valid until", "Date end"),
    "measure": ("measure_type", "Measure type", "Meas. type", "Measure type code", "Measure"),
    "additional": ("additional_code", "Additional code", "Add. code", "Additional codes"),
    "quota": ("quota", "Quota order number", "Order number", "Quota order no"),
    "description": ("description", "Goods description", "Notes"),
}


def _xml(z, name):
    raw = z.read(name)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise InputError("Excel workbook contains unsupported XML declarations")
    return ET.fromstring(raw)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _xlsx(path):
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > LIMIT:
                raise InputError(f"{path}: uncompressed workbook is too large")
            book = _xml(z, "xl/workbook.xml")
            sheets = [e for e in book.iter() if _local(e.tag) == "sheet"]
            if not sheets:
                raise InputError(f"{path}: workbook has no sheets")
            rid = next((v for k, v in sheets[0].attrib.items() if _local(k) == "id"), None)
            rels = _xml(z, "xl/_rels/workbook.xml.rels")
            target = next((e.attrib.get("Target") for e in rels if e.attrib.get("Id") == rid), None)
            if not target:
                raise InputError(f"{path}: cannot locate the first worksheet")
            name = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            shared = []
            if "xl/sharedStrings.xml" in z.namelist():
                root = _xml(z, "xl/sharedStrings.xml")
                for si in root:
                    shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
            date1904 = any(_local(e.tag) == "workbookPr" and e.attrib.get("date1904") in ("1", "true")
                           for e in book.iter())
            sheet = _xml(z, name)
            rows = []
            for row in sheet.iter():
                if _local(row.tag) != "row":
                    continue
                values = []
                numeric = set()
                for cell in row:
                    if _local(cell.tag) != "c":
                        continue
                    ref = cell.attrib.get("r", "")
                    letters = re.match(r"([A-Za-z]+)", ref)
                    if letters:
                        col = 0
                        for ch in letters.group(1).upper():
                            col = col * 26 + ord(ch) - 64
                        col -= 1
                    else:
                        col = len(values)
                    if col > 10000:
                        raise InputError(f"{path}: workbook has too many columns")
                    while len(values) <= col:
                        values.append("")
                    kind = cell.attrib.get("t", "n")
                    v = next((e.text or "" for e in cell if _local(e.tag) == "v"), "")
                    if any(_local(e.tag) == "f" for e in cell) and not v:
                        raise InputError(f"{path}: formula without a cached value in {ref or 'cell'}")
                    if kind == "s":
                        v = shared[int(v)]
                    elif kind == "inlineStr":
                        v = "".join(t.text or "" for t in cell.iter() if _local(t.tag) == "t")
                    elif kind == "e":
                        raise InputError(f"{path}: Excel error in {ref or 'cell'}: {v}")
                    elif kind == "n" and v:
                        numeric.add(col)
                    values[col] = v.strip()
                rows.append((int(row.attrib.get("r", len(rows) + 1)), values, numeric))
            return rows, ",", date1904
    except InputError:
        raise
    except (OSError, zipfile.BadZipFile, KeyError, ValueError, IndexError, ET.ParseError, RuntimeError) as e:
        raise InputError(f"{path}: cannot read Excel workbook: {e}")


def _columns(header):
    index = {}
    for i, h in enumerate(header):
        k = norm(h)
        if k:
            if k in index:
                raise InputError(f"duplicate column {h!r}")
            index[k] = i
    cols = {}
    for key, aliases in ALIASES.items():
        cols[key] = next((index[norm(a)] for a in aliases if norm(a) in index), None)
    return cols


def _day(value, where, numeric=False, date1904=False):
    if not value:
        return None
    if numeric and re.fullmatch(r"\d+(?:[.]\d+)?", value):
        try:
            epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
            return (epoch + timedelta(days=int(Decimal(value)))).date()
        except (OverflowError, ValueError):
            raise InputError(f"{where}: invalid Excel date {value!r}")
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y%m%d"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            pass
    raise InputError(f"{where}: invalid date {value!r}; use YYYY-MM-DD or DD-MM-YYYY")


def _origin(value, where):
    v = value.strip()
    up = v.upper()
    if up in ("", "*", "ALL", "ANY", "1011", "ERGA OMNES", "ERGA OMNIS", "THIRD COUNTRIES"):
        return "*"
    m = re.fullmatch(r"([A-Za-z]{2})(?:\s*[-:–]\s*.+)?", v)
    if m:
        return origin_code(m.group(1), where)
    m = re.fullmatch(r".+\s+\(([A-Za-z]{2})\)", v)
    if m:
        return origin_code(m.group(1), where)
    if re.match(r"^(?:1011|ERGA OMNES)\s*[-:–]", up):
        return "*"
    return None


def _measure(value):
    v = value.strip().casefold()
    if not v:
        return True
    if re.match(r"^103(?:\s|$|[-:])", v):
        return True
    return norm(v) in ("thirdcountryduty", "thirdcountryduties", "thirdcountrydutyergaomnes")


def _overlaps(a, b):
    af, bf = a.get("valid_from") or "0001-01-01", b.get("valid_from") or "0001-01-01"
    at, bt = a.get("valid_to") or "9999-12-31", b.get("valid_to") or "9999-12-31"
    return af <= bt and bf <= at


def load_tariffs(paths, encoding="utf-8-sig"):
    entries = {}
    counts = {}

    def count(reason):
        counts[reason] = counts.get(reason, 0) + 1

    for path in paths:
        excel = path != "-" and path.lower().endswith(".xlsx")
        if excel:
            rows, delimiter, date1904 = _xlsx(path)
        else:
            text = read_text(path, encoding)
            if not text.strip():
                raise InputError(f"{path}: file is empty")
            sample = text.splitlines()[:10]
            choices = [",", ";", "\t"]
            # Choose the delimiter that produces a recognizable header.
            def score(delim):
                best = (0, 0)
                for line in sample:
                    try:
                        fields = next(csv.reader([line], delimiter=delim))
                        keys = {norm(f) for f in fields}
                    except (csv.Error, StopIteration):
                        continue
                    hits = int(any(norm(a) in keys for a in ALIASES["hs"])) + int(
                        any(norm(a) in keys for a in ALIASES["duty"]))
                    best = max(best, (hits, len(fields)))
                return best
            delimiter = max(choices, key=score)
            rows = []
            try:
                reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), delimiter=delimiter, strict=True)
                for values in reader:
                    rows.append((reader.line_num, [v.strip() for v in values], set()))
            except csv.Error as e:
                raise InputError(f"{path}: invalid CSV: {e}")
            date1904 = False

        header_at = None
        cols = None
        seen_nonempty = 0
        for i, (_, values, _) in enumerate(rows):
            if not any(values):
                continue
            seen_nonempty += 1
            keys = {norm(v) for v in values}
            if any(norm(a) in keys for a in ALIASES["hs"]) and any(norm(a) in keys for a in ALIASES["duty"]):
                try:
                    cols = _columns(values)
                except InputError as e:
                    raise InputError(f"{path}: {e}")
                header_at = i
                break
            if seen_nonempty >= 10:
                break
        if cols is None:
            raise InputError(f"{path}: missing tariff header; expected hs_code and duty_rate (or Goods code and Duty)")

        width = len(rows[header_at][1])
        for line, values, numeric in rows[header_at + 1:]:
            if not any(values):
                continue
            where = f"{path}: line {line}"
            if len(values) > width and any(values[width:]):
                raise InputError(f"{where}: more fields than the header")

            def get(key):
                i = cols[key]
                return values[i].strip() if i is not None and i < len(values) else ""

            if not _measure(get("measure")):
                count("non-third-country measures skipped")
                continue

            raw_hs = get("hs")
            if excel and cols["hs"] in numeric and raw_hs.isdigit() and len(raw_hs) == 9:
                raw_hs = "0" + raw_hs
            hs = hs_code(raw_hs, where + " HS code")
            if not hs:
                raise InputError(f"{where}: empty HS code")
            origin = _origin(get("origin"), where)
            if origin is None:
                count("unsupported origin groups or names skipped")
                continue

            start = _day(get("from"), where + " start date", cols["from"] in numeric, date1904)
            end = _day(get("to"), where + " end date", cols["to"] in numeric, date1904)
            if start and end and end < start:
                raise InputError(f"{where}: end date is before start date")

            duty = get("duty")
            comparable = duty
            if delimiter != ",":
                comparable = re.sub(r"^(\d*),(\d+)(\s*%?)$", r"\1.\2\3", comparable)

            entry = {
                "hs_code": hs,
                "origin": origin,
                "duty_rate": None,
                "valid_from": start.isoformat() if start else None,
                "valid_to": end.isoformat() if end else None,
                "source": f"{os.path.basename(path)}:{line}",
            }
            if get("additional") or get("quota"):
                entry["unsupported"] = "additional-code or quota conditions"
            elif comparable.casefold() in ("free", "exempt"):
                entry["duty_rate"] = "0"
            else:
                m = re.fullmatch(r"(\d+(?:[.]\d*)?|[.]\d+)\s*%?", comparable)
                if m:
                    entry["duty_rate"] = plain(percent(m.group(1), where + " duty"))
                elif not duty:
                    entry["unsupported"] = "missing duty"
                elif re.search(r"(?:EUR|USD|€|/|\+|MIN|MAX|kg)", duty, re.I):
                    entry["unsupported"] = f"specific or compound duty ({duty})"
                else:
                    # Negative values and malformed input should not be silently ignored.
                    percent(comparable, where + " duty")
                    raise InputError(f"{where}: invalid duty {duty!r}")
            if entry.get("unsupported"):
                count("specific, conditional or missing duties retained as unsupported")

            key = (hs, origin)
            duplicate = False
            for old in entries.get(key, []):
                if _overlaps(old, entry):
                    same = all(old.get(k) == entry.get(k) for k in
                               ("duty_rate", "unsupported", "valid_from", "valid_to"))
                    if same:
                        duplicate = True
                        break
                    raise InputError(f"{where}: overlapping tariffs for {hs} / {origin}; conflicts with {old['source']}")
            if not duplicate:
                entries.setdefault(key, []).append(entry)

    result = [e for group in entries.values() for e in group]
    if not result:
        raise InputError("tariff file contains no usable tariff entries")
    warnings = [f"Tariff import: {n} {reason}." for reason, n in counts.items()]
    return result, warnings


class TariffBook:
    def __init__(self, entries):
        self.index = {}
        for e in entries:
            self.index.setdefault(e["hs_code"], []).append(e)

    def lookup(self, hs, origin, day):
        if not hs:
            return None
        for n in range(len(hs), 0, -1):
            best = None
            for e in self.index.get(hs[:n], []):
                if day is not None:
                    d = day.isoformat()
                    if e["valid_from"] and d < e["valid_from"]:
                        continue
                    if e["valid_to"] and d > e["valid_to"]:
                        continue
                if e["origin"] == origin and origin != "*":
                    return e
                if e["origin"] == "*":
                    best = e
            if best is not None:
                return best
        return None
