import json
from decimal import Decimal

from test_inputs import Base, ROOT

D = Decimal


class ParcelTests(Base):
    def setUp(self):
        super().setUp()
        self.orders = self.csvfile([
            ["#1", "EUR", "20", "DE", "3", "Shirt", "60", "A", "30", "12", "true"],
            ["#1", "", "", "", "1", "Digital", "10", "DIG", "", "", "false"],
            ["#2", "EUR", "0", "FR", "1", "Other", "20", "", "", "", "true"],
            ["#3", "EUR", "0", "US", "1", "Other", "20", "C", "", "", "true"],
        ], extra=("Discount Amount", "Taxes", "Lineitem requires shipping"), name="orders.csv")

    def calc(self, plan, *extra):
        p = self.write(plan, name="parcels.csv")
        code, out, err = self.run_cli(self.orders, "--parcels", p, "--date", "2026-12-31",
                                      "--format", "json", *extra)
        return code, json.loads(out) if out else None, err

    def test_split_and_proportional_charges(self):
        code, data, err = self.calc(
            """order,parcel,sku,quantity
#1,A,A,2
#1,B,A,1
""",
            "--insurance", "6", "--carrier-fee", "1", "--deduct-recorded-tax", "--ioss")
        self.assertEqual(code, 0, err)
        a, b, other = data["orders"]
        self.assertEqual([a["order"], b["order"], other["order"]], ["#1 / A", "#1 / B", "#2"])
        self.assertEqual((a["parent_order"], a["parcel"]), ("#1", "A"))
        self.assertEqual([a["units"], b["units"]], [2, 1])
        self.assertEqual([a["goods_eur"], b["goods_eur"]], ["100.00", "50.00"])
        self.assertEqual([a["shipping_eur"], b["shipping_eur"]], ["13.33", "6.67"])
        self.assertEqual([a["insurance_eur"], b["insurance_eur"]], ["4.00", "2.00"])
        self.assertEqual([a["already_paid_vat_eur"], b["already_paid_vat_eur"]], ["8.00", "4.00"])
        self.assertEqual([a["carrier_fee_eur"], b["carrier_fee_eur"]], ["1.00", "1.00"])
        self.assertTrue(a["ioss_eligible"] and b["ioss_eligible"])
        self.assertEqual(a["duty_regime"], "flat")
        self.assertEqual(data["summary"]["total"]["orders"], 3)

    def test_explicit_charges_dates_and_lines(self):
        code, data, err = self.calc(
            """order,parcel,line,quantity,shipping,insurance,date
"""
            """#1,early,1,1,3,0,2026-10-31
"""
            """#1,late,1,2,7,2,2026-12-31
"""
            """#2,single,1,1,,,
"""
            """#3,ignored,1,1,,,
""")
        self.assertEqual(code, 0, err)
        a, b = data["orders"][:2]
        self.assertEqual((a["date"], b["date"]), ("2026-10-31", "2026-12-31"))
        self.assertEqual((a["shipping_eur"], b["shipping_eur"]), ("3.00", "7.00"))
        self.assertEqual((a["handling_fee_eur"], b["handling_fee_eur"]), ("0.00", "2.00"))
        self.assertTrue(any("order #3 was skipped" in w for w in data["warnings"]))

    def test_validation(self):
        cases = [
            ("""order,parcel,sku,quantity
#1,A,A,1
""", "unassigned units"),
            ("""order,parcel,sku,quantity
#1,A,A,4
""", "exceeds"),
            ("""order,parcel,sku,quantity
#1,A,DIG,1
""", "no physical item"),
            ("""order,parcel,sku,quantity
#9,A,A,1
""", "unknown order"),
            ("""order,parcel,sku,quantity
#1,A,A,0
""", "outside the allowed range"),
            ("""order,parcel,line,sku,quantity
#1,A,1,X,3
""", "does not match"),
            ("""order,parcel,line,quantity
#1,A,2,3
""", "no physical line"),
            ("""order,parcel,sku,quantity,shipping
#1,A,A,1,2
#1,B,A,2,
""", "every parcel"),
            ("""order,parcel,sku,quantity,shipping
#1,A,A,1,2
#1,A,A,2,3
""", "conflicting shipping"),
            ("""order,parcel,sku,quantity,unknown
#1,A,A,3,1
""", "unknown column"),
        ]
        for plan, message in cases:
            with self.subTest(plan=plan):
                code, _, err = self.calc(plan)
                self.assertEqual(code, 2)
                self.assertIn(message, err)

    def test_cli_overrides_protection_and_formats(self):
        plan = """order,parcel,sku,quantity,shipping
#1,A,A,3,5
"""
        code, _, err = self.calc(plan, "--shipping", "10")
        self.assertEqual(code, 2)
        self.assertIn("--shipping conflicts", err)
        p = self.write(plan, name="parcels.csv")
        code, _, err = self.run_cli(self.orders, "--parcels", p, "-o", p)
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        code, _, err = self.run_cli("--country", "DE", "--value", "10", "--parcels", p)
        self.assertEqual(code, 2)

        base = [str(ROOT / "examples/orders.csv"), "--products", str(ROOT / "examples/products.csv"),
                "--exchange-file", str(ROOT / "examples/exchange.json"), "--date", "2026-12-31",
                "--parcels", str(ROOT / "examples/parcels.csv")]
        code, out, err = self.run_cli(*base, "--format", "csv")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.splitlines()[0].startswith("order,parent_order,parcel,"))
        code, out, err = self.run_cli(*base)
        self.assertEqual(code, 0, err)
        self.assertIn("#2002 / A", out)
        code, out, err = self.run_cli(*base[:-2], "--format", "json", "--shipping", "9")
        self.assertEqual(code, 0, err)
        whole = next(o for o in json.loads(out)["orders"] if o["order"] == "#2001")

        p = self.write("""order,parcel,sku,quantity
#2001,A,TEE-01,1
#2001,B,TEE-01,2
#2001,B,TOTE-01,1
""",
                       name="proportional.csv")
        code, out, err = self.run_cli(*base[:-2], "--parcels", p, "--format", "json", "--shipping", "9")
        self.assertEqual(code, 0, err)
        parts = [o for o in json.loads(out)["orders"] if o.get("parent_order") == "#2001"]
        self.assertEqual(sum(D(o["shipping_eur"]) for o in parts), D(whole["shipping_eur"]))
        self.assertEqual(sum(D(o["goods_eur"]) for o in parts), D(whole["goods_eur"]))

    def test_duplicate_skus_are_consumed_in_order(self):
        orders = self.csvfile([
            ["#1", "EUR", "0", "DE", "1", "Shirt", "10", "A"],
            ["#1", "", "", "", "2", "Shirt", "20", "A"],
        ], name="duplicates.csv")
        p = self.write("""order,parcel,sku,quantity
#1,A,A,2
#1,B,A,1
""", name="parcels.csv")
        code, out, err = self.run_cli(orders, "--parcels", p, "--date", "2026-12-31", "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertEqual([o["goods_eur"] for o in json.loads(out)["orders"]], ["30.00", "20.00"])
