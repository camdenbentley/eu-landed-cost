import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path

from eu_landed_cost.cli import main
from eu_landed_cost.common import InputError
from eu_landed_cost.inputs import allocate, load_orders, load_products
from eu_landed_cost.rates import load_rates

D = Decimal
ROOT = Path(__file__).resolve().parents[1]
HEADER = ["Name", "Currency", "Shipping", "Shipping Country", "Lineitem quantity",
          "Lineitem name", "Lineitem price", "Lineitem sku"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data = load_rates()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, content, name="input.csv", encoding="utf-8"):
        p = self.dir / name
        p.write_text(content, encoding=encoding)
        return str(p)

    def csvfile(self, rows, extra=(), name="input.csv"):
        buf = io.StringIO(newline="")
        w = csv.writer(buf)
        w.writerow(HEADER + list(extra))
        w.writerows(rows)
        return self.write(buf.getvalue(), name)

    def load(self, rows, extra=(), **kw):
        return load_orders([self.csvfile(rows, extra)], self.data, **kw)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()


class InputTests(Base):
    def test_fixture_discounts_and_quoted_fields(self):
        orders, skipped, warnings = load_orders([str(ROOT / "tests/fixtures/shopify.csv")], self.data)
        self.assertEqual(len(orders), 2)
        self.assertEqual(orders[0].lines[0].name, "Shirt, blue")
        self.assertEqual([l.net for l in orders[0].lines], [D(54), D(36)])
        self.assertEqual(orders[0].shipping, D(10))
        self.assertEqual(orders[1].country, "FR")
        self.assertEqual(orders[1].lines[0].net, D(45))
        self.assertEqual(skipped, [])
        self.assertEqual(warnings, [])

    def test_line_and_order_discounts_not_double_counted(self):
        rows = [
            ["#1", "EUR", "5", "DE", "1", "A", "60", "A", "6", "10"],
            ["#1", "", "", "", "1", "B", "40", "B", "0", ""],
        ]
        orders, _, _ = self.load(rows, ["Lineitem discount", "Discount Amount"])
        lines = orders[0].lines
        self.assertEqual(sum(l.discount for l in lines), D(10))
        self.assertEqual(sum(l.net for l in lines), D(90))

    def test_excessive_discount_warns(self):
        orders, _, _ = self.load([["#1", "EUR", "5", "DE", "1", "A", "10", "A", "15"]], ["Discount Amount"])
        self.assertEqual(orders[0].lines[0].net, 0)
        self.assertTrue(orders[0].warnings)
        with self.assertRaises(InputError):
            self.load([["#1", "EUR", "5", "DE", "1", "A", "10", "A", "11"]], ["Lineitem discount"])

    def test_skipped_orders(self):
        fields = ["Financial Status", "Cancelled at", "Lineitem requires shipping"]
        orders, skipped, warnings = self.load([
            ["#1", "USD", "", "US", "1", "A", "10", "A", "paid", "", "true"],
            ["#2", "EUR", "", "DE", "1", "A", "10", "A", "voided", "", "true"],
            ["#3", "EUR", "", "DE", "1", "A", "10", "A", "paid", "2026-12-01", "true"],
            ["#4", "EUR", "", "DE", "1", "A", "10", "A", "refunded", "", "true"],
            ["#5", "EUR", "", "", "1", "A", "10", "A", "paid", "", "true"],
            ["#6", "EUR", "", "DE", "1", "Ebook", "10", "A", "paid", "", "false"],
            ["#7", "EUR", "0", "DE", "1", "A", "10", "A", "partially_refunded", "", "true"],
            ["#7", "", "", "", "1", "Ebook", "4", "E", "", "", "false"],
        ], fields)
        self.assertEqual([o.name for o in orders], ["#7"])
        self.assertEqual(len(orders[0].lines), 1)
        self.assertEqual(len(skipped), 6)
        self.assertTrue(any("missing shipping country" in w for w in warnings))
        self.assertEqual(len(orders[0].warnings), 2)

    def test_noncontiguous_and_repeated_shipping(self):
        orders, _, _ = self.load([
            ["#1", "EUR", "5.00", "DE", "1", "A", "10", "A"],
            ["#2", "EUR", "0", "FR", "1", "A", "10", "A"],
            ["#1", "", "5", "", "1", "B", "20", "B"],
        ])
        self.assertEqual(len(orders), 2)
        self.assertEqual(len(orders[0].lines), 2)
        self.assertEqual(orders[0].shipping, D(5))
        with self.assertRaisesRegex(InputError, "conflicting"):
            self.load([
                ["#1", "EUR", "5", "DE", "1", "A", "10", "A"],
                ["#1", "", "6", "", "1", "B", "20", "B"],
            ])

    def test_invalid_values(self):
        base = ["#1", "EUR", "5", "DE", "1", "A", "10", "A"]
        for idx, value in [(0, ""), (1, "dollars"), (2, "-1"), (4, "1.5"), (4, ""),
                           (4, "-2"), (6, "NaN"), (6, "Infinity"), (6, "1,20"), (6, "")]:
            row = list(base)
            row[idx] = value
            with self.subTest(idx=idx, value=value), self.assertRaises(InputError):
                self.load([row])

    def test_zero_quantity_and_empty_continuation(self):
        orders, skipped, _ = self.load([
            ["#1", "EUR", "5", "DE", "1", "A", "10", "A"],
            ["#1", "", "", "", "", "", "", ""],
            ["#1", "", "", "", "0", "B", "10", "B"],
            ["#2", "EUR", "5", "DE", "0", "B", "10", "B"],
        ])
        self.assertEqual(len(orders[0].lines), 1)
        self.assertEqual(skipped[0]["order"], "#2")

    def test_bom_semicolon_and_multiline(self):
        text = ';'.join(HEADER) + '\n#1;EUR;3;DE;1;"Two\nlines";10;A\n'
        p = self.write(text, encoding="utf-8-sig")
        orders, _, _ = load_orders([p], self.data)
        self.assertEqual(orders[0].lines[0].name, "Two\nlines")

    def test_bad_csv_structure(self):
        for text in [
            "",
            "Name,Currency\n#1,EUR\n",
            ",".join(HEADER) + ",Name\n",
            ",".join(HEADER) + "\n#1,EUR,3,DE,1,A,10,A,extra\n",
            ",".join(HEADER) + '\n#1,EUR,3,DE,1,"unclosed,10,A\n',
        ]:
            with self.subTest(text=text), self.assertRaises(InputError):
                load_orders([self.write(text)], self.data)

    def test_currency_defaults(self):
        p = self.write("Name,Shipping Country,Lineitem quantity,Lineitem price\n#1,DE,1,10\n")
        with self.assertRaisesRegex(InputError, "no currency"):
            load_orders([p], self.data)
        orders, _, warnings = load_orders([p], self.data, default_currency="USD")
        self.assertEqual(orders[0].currency, "USD")
        self.assertTrue(warnings)
        with self.assertRaisesRegex(InputError, "conflicts"):
            self.load([["#1", "EUR", "0", "DE", "1", "A", "10", "A"]], default_currency="USD")

    def test_duplicate_orders_across_files(self):
        a = self.csvfile([["#1", "EUR", "0", "DE", "1", "A", "10", "A"]], name="a.csv")
        b = self.csvfile([["#1", "EUR", "0", "DE", "1", "A", "10", "A"]], name="b.csv")
        with self.assertRaisesRegex(InputError, "more than one"):
            load_orders([a, b], self.data)

    def test_products(self):
        p = self.write("sku,hs_code,country_of_origin,customs_value,currency,duty_rate,vat_rate,excise,preferential\n"
                       "001,6109.10.00,gr,12.50,USD,12%,DE:7;GR:6,no,yes\n")
        prod = load_products(p, self.data)["001"]
        self.assertEqual(prod.hs_code, "61091000")
        self.assertEqual(prod.origin, "EL")
        self.assertEqual(prod.customs_value, D("12.50"))
        self.assertEqual(prod.duty_rate, D(12))
        self.assertEqual(prod.vat_rates, {"DE": D(7), "EL": D(6)})
        self.assertTrue(prod.preferential)

    def test_shopify_product_export(self):
        p = self.write("Handle,Title,Variant SKU,Variant Harmonized System Code,Country Code of Origin\n"
                       "shirt,Shirt,TEE,610910,US\nshirt,,,,\n")
        products = load_products(p, self.data)
        self.assertEqual(list(products), ["TEE"])
        self.assertEqual(products["TEE"].hs_code, "610910")

    def test_bad_products(self):
        for text in [
            "sku,hs_code\nA,12345\n",
            "sku,hs_code\nA,610910\nA,610910\n",
            "sku,duty\nA,10\n",
            "sku,vat_rate\nA,US:10\n",
            "sku,vat_rate\nA,101\n",
            "sku,country_of_origin\nA,USA\n",
            "sku,excise\nA,maybe\n",
            "sku,hs_code\n,610910\n",
        ]:
            with self.subTest(text=text), self.assertRaises(InputError):
                load_products(self.write(text), self.data)

    def test_rate_overrides(self):
        p = self.write(json.dumps({"countries": {"GR": {"standard_vat": 23}}}), "rates.json")
        d = load_rates(p)
        self.assertEqual(d["countries"]["EL"]["standard_vat"], 23)
        self.assertEqual(d["countries"]["DE"]["standard_vat"], 19)
        self.assertEqual(d["countries"]["EL"]["sources"], ["user_override"])
        self.assertEqual(load_rates()["countries"]["EL"]["standard_vat"], 24)

    def test_bad_rate_overrides(self):
        periods = json.loads((ROOT / "src/eu_landed_cost/data/rates.json").read_text())["periods"]
        periods[1]["from"] = "2026-06-01"
        for content in [
            "[]", "{", '{"countries":{"DE":{"standard_vat":-1}}}',
            '{"countries":{"XX":{"standard_vat":10}}}',
            '{"countries":{"DE":{"standard":10}}}',
            '{"countries":[]}', '{"periods":[]}',
            '{"tariffs":[{"hs_code":"6109","duty_rate":-2}]}',
            '{"countries":{"DE":{"standard_vat":10,"standard_vat":11}}}',
            json.dumps({"periods": periods}),
        ]:
            with self.subTest(content=content), self.assertRaises(InputError):
                load_rates(self.write(content, "rates.json"))

    def test_allocation_zero_tail(self):
        parts = allocate(D(1), [D(1), D(2), D(0)])
        self.assertEqual(sum(parts), D(1))
        self.assertEqual(parts[2], 0)


class CliTests(Base):
    def test_example_formats(self):
        args = ["calc", str(ROOT / "examples/orders.csv"), "--products", str(ROOT / "examples/products.csv"),
                "--eur-rate", "USD=0.9", "--date", "2026-12-31"]
        code, out, err = self.run_cli(*args, "--format", "json")
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual([o["order"] for o in report["orders"]], ["#2001", "#2002", "#2003", "#2005"])
        self.assertEqual(report["summary"]["total"]["goods_eur"], "412.50")
        code, out, err = self.run_cli(*args, "--format", "csv")
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["duty_eur"], "6.00")
        code, out, _ = self.run_cli(*args, "--summary", "--format", "csv")
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(rows[-1]["country"], "TOTAL")
        code, out, _ = self.run_cli(*args)
        self.assertIn("Estimate only", out)

    def test_quick_defaults_and_currency(self):
        code, out, err = self.run_cli("--country", "Finland", "--value", "100", "--date", "2026-12-31",
                                      "--currency", "USD", "--eur-rate", "1", "--format", "json")
        self.assertEqual(code, 0, err)
        r = json.loads(out)["orders"][0]
        self.assertEqual(r["vat_eur"], "26.78")
        self.assertEqual(r["warnings"], [])

    def test_cli_exchange_file_override(self):
        code, out, err = self.run_cli("--country", "DE", "--value", "100", "--currency", "USD",
                                      "--exchange-file", str(ROOT / "examples/exchange.json"),
                                      "--eur-rate", "0.5", "--date", "2026-12-31", "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["orders"][0]["goods_eur"], "50.00")

    def test_errors(self):
        cases = [
            ["calc"],
            ["--country", "US", "--value", "10"],
            ["--country", "DE", "--value", "10", "--items", "0"],
            ["--country", "DE", "--value", "10", "--items", "2", "--hs-code", "610910"],
            ["--country", "DE"],
            ["--country", "DE", "--value", "10", "--currency", "USD"],
            ["--country", "DE", "--value", "10", "--mode", "ddu", "--absorb-customs"],
            ["calc", str(ROOT / "examples/orders.csv"), "--country", "DE"],
            ["calc", str(ROOT / "examples/orders.csv")],
            ["--country", "DE", "--value", "10", "--date", "2026-02-30"],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 2)
                self.assertIn("error:", err)
                self.assertEqual(out, "")

    def test_strict_incomplete(self):
        args = ["--country", "DE", "--value", "200", "--date", "2026-12-31", "--format", "json"]
        self.assertEqual(self.run_cli(*args)[0], 0)
        code, out, _ = self.run_cli(*args, "--strict")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["orders"][0]["status"], "incomplete")

    def test_output_protection(self):
        p = self.csvfile([["#1", "EUR", "0", "DE", "1", "A", "10", "A"]])
        before = Path(p).read_text()
        code, _, err = self.run_cli(p, "--output", p)
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(Path(p).read_text(), before)
        out = self.dir / "result.csv"
        code, stdout, _ = self.run_cli(p, "--format", "csv", "--output", str(out), "--date", "2026-12-31")
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertIn("#1", out.read_text())

    def test_csv_formula_escaped(self):
        p = self.csvfile([["=1+1", "EUR", "0", "DE", "1", "A", "10", "A"]])
        code, out, _ = self.run_cli(p, "--format", "csv", "--date", "2026-12-31")
        self.assertEqual(code, 0)
        self.assertEqual(list(csv.DictReader(io.StringIO(out)))[0]["order"], "'=1+1")

    def test_rates_roundtrip(self):
        code, out, _ = self.run_cli("rates", "--export")
        self.assertEqual(code, 0)
        p = self.write(out, "export.json")
        code2, out2, err = self.run_cli("rates", "--export", "--rates-file", p)
        self.assertEqual(code2, 0, err)
        self.assertEqual(json.loads(out), json.loads(out2))
        code, out, _ = self.run_cli("rates")
        self.assertIn("https://europa.eu/", out)
        code, out, _ = self.run_cli("rates", "--format", "csv")
        self.assertEqual(len(list(csv.DictReader(io.StringIO(out)))), 27)

    def test_checkout_cli(self):
        code, out, err = self.run_cli("checkout-table", "--countries", "DE,FR", "--bands", "50,150",
                                      "--date", "2026-12-31", "--format", "csv")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(list(csv.DictReader(io.StringIO(out)))), 4)
        code, out, err = self.run_cli("checkout-table", "--countries", "DE", "--bands", "200",
                                      "--hs-code", "610910", "--origin", "US",
                                      "--rates-file", str(ROOT / "examples/overrides.json"),
                                      "--date", "2026-12-31", "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["rows"][-1]["duty_eur"], "22.00")

    def test_stdin_module(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        p = subprocess.run([sys.executable, "-m", "eu_landed_cost", "calc", "-", "--date", "2026-12-31",
                            "--format", "json"], input=(ROOT / "tests/fixtures/shopify.csv").read_bytes(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        self.assertEqual(len(json.loads(p.stdout)["orders"]), 2)


if __name__ == "__main__":
    unittest.main()
