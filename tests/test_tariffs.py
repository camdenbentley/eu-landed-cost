import json
import zipfile
from datetime import date
from html import escape

from test_inputs import Base, ROOT

from eu_landed_cost.common import InputError
from eu_landed_cost.tariffs import TariffBook, load_tariffs


class TariffTests(Base):
    def calc(self, tariff, *extra, day="2026-12-31", hs="6109.10", origin="US"):
        code, out, err = self.run_cli(
            "--country", "FR", "--value", "200", "--hs-code", hs, "--origin", origin,
            "--tariff-file", tariff, "--date", day, "--format", "json", *extra)
        return code, json.loads(out) if out else None, err

    def test_origin_dates_and_prefixes(self):
        p = self.write(
            "hs_code,origin,duty_rate,valid_from,valid_to\n"
            "6109,*,12%,2026-01-01,\n"
            "6109.10,US,10,2026-01-01,2026-12-30\n"
            "6109.10,US,8,2026-12-31,2027-01-31\n"
            "0101,GR,free,,\n")
        for day, origin, expected in [
            ("2026-12-30", "US", "20.00"),
            ("2026-12-31", "US", "16.00"),
            ("2027-02-01", "US", "24.00"),
            ("2026-12-31", "CN", "24.00"),
        ]:
            code, data, err = self.calc(p, day=day, origin=origin)
            self.assertEqual(code, 0, err)
            self.assertEqual(data["orders"][0]["duty_eur"], expected)
        entries, _ = load_tariffs([p])
        self.assertEqual(TariffBook(entries).lookup("010121", "EL", date(2026, 12, 31))["duty_rate"], "0")

    def test_manual_and_product_priority(self):
        p = str(ROOT / "examples/tariffs.csv")
        code, data, err = self.calc(p, "--rates-file", str(ROOT / "examples/overrides.json"))
        self.assertEqual(code, 0, err)
        self.assertEqual(data["orders"][0]["duty_eur"], "22.00")

        specific = self.write("hs_code,duty_rate\n610910,5\n")
        code, data, err = self.calc(specific, "--rates-file", str(ROOT / "examples/overrides.json"))
        self.assertEqual(data["orders"][0]["duty_eur"], "10.00")

        args = ["calc", str(ROOT / "examples/orders.csv"), "--products", str(ROOT / "examples/products.csv"),
                "--exchange-file", str(ROOT / "examples/exchange.json"), "--date", "2026-12-31", "--format", "json"]
        base = self.run_cli(*args)
        imported = self.run_cli(*args, "--tariff-file", p)
        self.assertEqual(imported[0], 0, imported[2])
        self.assertEqual(json.loads(base[1]), json.loads(imported[1]))

        code, out, err = self.run_cli("--country", "DE", "--value", "50", "--hs-code", "6109",
                                      "--tariff-file", p, "--date", "2026-12-31", "--format", "json")
        self.assertEqual(json.loads(out)["orders"][0]["duty_eur"], "3.00")

    def test_measures_and_unsupported_duties(self):
        p = self.write(
            "Tariff export\n"
            "Goods code;Origin;Measure type;Duty\n"
            "6109;1011 - ERGA OMNES;103 - Third country duty;12,5 %\n"
            "6109;VN;142 - Tariff preference;0 %\n"
            "6203;US;103;2 EUR/kg\n"
            "4202;1008;103;4 %\n", name="tariffs.csv")
        code, data, err = self.calc(p)
        self.assertEqual(code, 0, err)
        self.assertEqual(data["orders"][0]["duty_eur"], "25.00")
        self.assertEqual(len(data["warnings"]), 3)

        code, data, err = self.calc(p, "--default-duty-rate", "20", "--strict", hs="6203")
        self.assertEqual(code, 3)
        self.assertEqual(data["orders"][0]["status"], "incomplete")
        self.assertIsNone(data["orders"][0]["duty_eur"])

        args = ["checkout-table", "--countries", "DE", "--bands", "200", "--items", "2",
                "--hs-code", "6203", "--origin", "US", "--tariff-file", p,
                "--date", "2026-12-31", "--format", "json", "--default-duty-rate", "20"]
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, err)
        self.assertIn("incomplete", out)
        code, out, err = self.run_cli(*args, "--duty-rate", "7")
        self.assertEqual(code, 0, err)
        self.assertNotIn('"status": "incomplete"', out)

    def test_checkout_imported_tariff(self):
        code, out, err = self.run_cli(
            "checkout-table", "--countries", "DE", "--bands", "200", "--hs-code", "6109",
            "--tariff-file", str(ROOT / "examples/tariffs.csv"), "--date", "2026-12-31", "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertIn('"duty_eur": "24.00"', out)

    def test_invalid_and_duplicate_rows(self):
        p = self.write("hs_code,duty_rate\n6109,12\n6109,12\n")
        self.assertEqual(len(load_tariffs([p])[0]), 1)
        bad = [
            "",
            "foo,bar\n1,2\n",
            "hs_code,duty_rate\n6109,abc\n",
            "hs_code,duty_rate\n6109,-2\n",
            "hs_code,duty_rate\n123,2\n",
            "hs_code,duty_rate\n6109,2\n6109,3\n",
            "hs_code,duty_rate,valid_from,valid_to\n6109,2,2027-01-01,2026-01-01\n",
            "hs_code,duty_rate,valid_from\n6109,2,yesterday\n",
            "hs_code,hs_code,duty_rate\n6109,6109,3\n",
        ]
        for content in bad:
            with self.subTest(content=content):
                with self.assertRaises(InputError):
                    load_tariffs([self.write(content)])

    def test_output_protection(self):
        p = self.write("hs_code,duty_rate\n6109,12\n")
        code, _, err = self.calc(p, "--output", p)
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)

    def workbook(self, rows):
        p = self.dir / "tariff.xlsx"
        xmlrows = []
        for i, row in enumerate(rows, 1):
            cells = []
            for j, value in enumerate(row):
                ref = chr(65 + j) + str(i)
                if isinstance(value, (int, float)):
                    cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                else:
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
            xmlrows.append(f'<row r="{i}">' + "".join(cells) + "</row>")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/workbook.xml",
                       '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                       '<sheets><sheet name="Tariffs" sheetId="1" r:id="rId1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels",
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml",
                       '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                       + "".join(xmlrows) + "</sheetData></worksheet>")
        return str(p)

    def test_excel_and_tsv(self):
        p = self.workbook([
            ["Goods code", "Origin", "Duty", "Start date"],
            ["6109", "*", 12, 46023],
            [101210000, "US", "4 %", ""],
        ])
        code, data, err = self.calc(p)
        self.assertEqual(code, 0, err)
        self.assertEqual(data["orders"][0]["duty_eur"], "24.00")
        entries, _ = load_tariffs([p])
        self.assertEqual(entries[0]["valid_from"], "2026-01-01")
        self.assertEqual(entries[1]["hs_code"], "0101210000")

        tsv = self.write("hs_code\tduty_rate\torigin\n6109\t11\tUS\n", name="tariff.tsv")
        code, data, err = self.calc(tsv)
        self.assertEqual(code, 0, err)
        self.assertEqual(data["orders"][0]["duty_eur"], "22.00")

        bad = self.dir / "bad.xlsx"
        bad.write_bytes(b"not a workbook")
        with self.assertRaises(InputError):
            load_tariffs([str(bad)])
