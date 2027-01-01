import csv
import io
import json

from test_inputs import Base, ROOT


class RefundTests(Base):
    def setUp(self):
        super().setUp()
        self.orders = self.csvfile([
            ["#1", "EUR", "20", "DE", "2", "Shirt", "80", "A", "40", "16", "partially_refunded", "20"],
            ["#1", "", "", "", "1", "Bag", "40", "B", "", "", "", ""],
            ["#2", "EUR", "0", "FR", "1", "Other", "20", "C", "", "", "", ""],
            ["#3", "EUR", "0", "DE", "1", "Other", "20", "C", "", "", "refunded", ""],
        ], extra=("Discount Amount", "Taxes", "Financial Status", "Refunded Amount"), name="orders.csv")

    def calc(self, plan, *extra, fmt="json"):
        p = self.write(plan.replace("|", chr(10)) + chr(10), name="refunds.csv")
        code, out, err = self.run_cli(self.orders, "--refunds", p, "--date", "2026-12-31",
                                      "--format", fmt, *extra)
        return code, (json.loads(out) if out and fmt == "json" else out), err

    def test_remove_units_and_recalculate(self):
        code, data, err = self.calc(
            "order,sku,quantity,shipping_refund,insurance_refund|#1,A,1,5,2",
            "--insurance", "4", "--deduct-recorded-tax")
        self.assertEqual(code, 0, err)
        a, b = data["orders"]
        # Original goods: 160 + 40 - 40 = 160; one shirt remains worth 64, plus bag 32.
        self.assertEqual(a["goods_eur"], "96.00")
        self.assertEqual(a["units"], 2)
        self.assertEqual(a["refunded_units"], 1)
        self.assertEqual(a["shipping_eur"], "15.00")
        self.assertEqual(a["insurance_eur"], "2.00")
        self.assertEqual(a["already_paid_vat_eur"], "9.60")
        self.assertEqual(a["duty_regime"], "flat")
        self.assertFalse(any("estimate uses the original line items" in w for w in a["warnings"]))
        self.assertNotIn("refunded_units", b)

    def test_cumulative_refunds_by_line(self):
        code, data, err = self.calc("order,line,quantity|#1,1,1|#1,1,1")
        self.assertEqual(code, 0, err)
        a = data["orders"][0]
        self.assertEqual(a["goods_eur"], "32.00")
        self.assertEqual(a["customs_items"], 1)
        self.assertEqual(a["shipping_eur"], "20.00")

    def test_skip_empty_order_and_previously_skipped(self):
        code, data, err = self.calc("order,sku,quantity|#2,C,1|#3,C,1")
        self.assertEqual(code, 0, err)
        self.assertEqual([o["order"] for o in data["orders"]], ["#1"])
        self.assertIn({"order": "#2", "reason": "no physical items remaining after refund"}, data["skipped"])
        self.assertTrue(any("order #3 was skipped" in w for w in data["warnings"]))
        self.assertTrue(any("estimate uses the original line items" in w for w in data["orders"][0]["warnings"]))

    def test_errors(self):
        cases = [
            ("order,sku,quantity|#1,A,3", "exceeds"),
            ("order,sku,quantity|#1,A,1|#1,A,2", "exceeds"),
            ("order,sku,quantity|#9,A,1", "unknown order"),
            ("order,sku,quantity|#1,A,0", "outside the allowed range"),
            ("order,sku,quantity,shipping_refund|#1,A,1,21", "exceeds the shipping"),
            ("order,sku,quantity,insurance_refund|#1,A,1,1", "exceeds the insurance"),
            ("order,sku,quantity,unknown|#1,A,1,1", "unknown column"),
            ("order,quantity|#1,1", "sku or line column is required"),
        ]
        for plan, message in cases:
            with self.subTest(plan=plan):
                code, _, err = self.calc(plan)
                self.assertEqual(code, 2)
                self.assertIn(message, err)

    def test_refund_before_splitting_and_outputs(self):
        parcels = self.write(
            chr(10).join(["order,parcel,sku,quantity", "#1,one,A,1", "#1,two,B,1", ""]),
            name="parcels.csv")
        code, out, err = self.calc("order,sku,quantity|#1,A,1", "--parcels", parcels, fmt="csv")
        self.assertEqual(code, 0, err)
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual([r["order"] for r in rows], ["#1 / one", "#1 / two", "#2"])
        self.assertEqual(rows[0]["refunded_units"], "1")
        self.assertEqual(rows[2]["refunded_units"], "")

        p = self.write(chr(10).join(["order,sku,quantity", "#1,A,1", ""]), name="refunds.csv")
        code, _, err = self.run_cli(self.orders, "--refunds", p, "-o", p)
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        code, _, err = self.run_cli("--country", "DE", "--value", "10", "--refunds", p)
        self.assertEqual(code, 2)

        single = self.csvfile([["#1", "EUR", "0", "DE", "2", "Shirt", "20", "A"]], name="single.csv")
        code, out, err = self.run_cli(single, "--refunds", p, "--date", "2026-12-31")
        self.assertEqual(code, 0, err)
        self.assertIn("| Refunded units removed | 1 |", out)

    def test_example(self):
        code, out, err = self.run_cli(
            str(ROOT / "examples/orders.csv"), "--products", str(ROOT / "examples/products.csv"),
            "--exchange-file", str(ROOT / "examples/exchange.json"), "--date", "2026-12-31",
            "--refunds", str(ROOT / "examples/refunds.csv"), "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["summary"]["total"]["goods_eur"], "376.50")
