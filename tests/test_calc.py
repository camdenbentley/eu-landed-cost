import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from eu_landed_cost.calc import Exchange, Options, build_exchange, calculate, summarize
from eu_landed_cost.checkout import checkout_rows
from eu_landed_cost.common import InputError
from eu_landed_cost.inputs import Line, Order, Product
from eu_landed_cost.rates import load_rates, tariff_for

D = Decimal
ROOT = Path(__file__).resolve().parents[1]


class CalcTests(unittest.TestCase):
    def setUp(self):
        self.data = load_rates()

    def calc(self, value="100", dest="DE", lines=None, products=None, shipping="0",
             cur="EUR", fx=None, day="2026-12-31", order_kw=None, **kw):
        if lines is None:
            lines = [Line("A", "Product A", 1, D(value))]
        order = Order("T", dest, cur, lines, shipping=D(shipping), **(order_kw or {}))
        return calculate(order, self.data, fx or Exchange(), products or {},
                         Options(day=date.fromisoformat(day), **kw))

    def test_low_value_totals(self):
        r = self.calc("89", shipping="15", lines=[
            Line("A", "A", 1, D("29")), Line("B", "B", 1, D("30")), Line("C", "C", 1, D("30"))])
        self.assertEqual(r["goods_eur"], "89.00")
        self.assertEqual(r["duty_eur"], "9.00")
        self.assertEqual(r["handling_fee_eur"], "6.00")
        self.assertEqual(r["vat_base_eur"], "119.00")
        self.assertEqual(r["vat_eur"], "22.61")
        self.assertEqual(r["collect_at_checkout_eur"], "37.61")
        self.assertEqual(r["landed_cost_eur"], "141.61")
        self.assertTrue(r["ioss_eligible"])

    def test_quantity_does_not_multiply_flat_duty(self):
        r = self.calc(lines=[Line("A", "A", 5, D("10"))])
        self.assertEqual(r["units"], 5)
        self.assertEqual(r["customs_items"], 1)
        self.assertEqual(r["duty_eur"], "3.00")

    def test_grouping_by_declaration(self):
        lines = [Line("A", "A", 1, D("20")), Line("B", "B", 1, D("20")), Line("C", "C", 1, D("20"))]
        products = {
            "A": Product("A", hs_code="6109100010", origin="US"),
            "B": Product("B", hs_code="6109100090", origin="US"),
            "C": Product("C", hs_code="6109101090", origin="US"),
        }
        self.assertEqual(self.calc(lines=lines, products=products, declaration="H7")["duty_eur"], "3.00")
        self.assertEqual(self.calc(lines=lines, products=products, declaration="H6")["duty_eur"], "6.00")
        self.assertEqual(self.calc(lines=lines, products=products, declaration="H1")["duty_eur"], "9.00")

    def test_different_origins_separate(self):
        lines = [Line("A", "A", 1, D("20")), Line("B", "B", 1, D("20"))]
        products = {"A": Product("A", hs_code="610910", origin="US"),
                    "B": Product("B", hs_code="610910", origin="CN")}
        self.assertEqual(self.calc(lines=lines, products=products)["customs_items"], 2)

    def test_repeated_unclassified_sku(self):
        lines = [Line("A", "A", 1, D("20")), Line("A", "A", 2, D("20"))]
        r = self.calc(lines=lines)
        self.assertEqual(r["customs_items"], 1)
        self.assertTrue(any("no HS code" in w for w in r["warnings"]))

    def test_threshold_boundary_excludes_shipping(self):
        p = {"A": Product("A", hs_code="610910", duty_rate=D("10"))}
        at = self.calc("150", shipping="30", products=p)
        above = self.calc("150.01", shipping="30", products=p)
        self.assertEqual(at["duty_regime"], "flat")
        self.assertTrue(at["ioss_eligible"])
        self.assertEqual(above["duty_regime"], "normal")
        self.assertFalse(above["ioss_eligible"])
        self.assertEqual(above["duty_eur"], "18.00")
        self.assertEqual(above["handling_fee_eur"], "2.00")

    def test_high_value_calculation(self):
        p = {"A": Product("A", hs_code="610910", duty_rate=D("12"))}
        r = self.calc("200", dest="FR", shipping="20", products=p, order_kw={"insurance": D("5")})
        self.assertEqual(r["duty_eur"], "27.00")
        self.assertEqual(r["vat_base_eur"], "254.00")
        self.assertEqual(r["vat_eur"], "50.80")
        self.assertEqual(r["landed_cost_eur"], "304.80")
        r2 = self.calc("200", dest="FR", shipping="20", products=p, duty_excludes_shipping=True)
        self.assertEqual(r2["duty_eur"], "24.00")
        self.assertEqual(r2["vat_base_eur"], "246.00")

    def test_missing_duty_is_not_zero(self):
        r = self.calc("200")
        self.assertEqual(r["status"], "incomplete")
        for k in ("duty_eur", "vat_eur", "landed_cost_eur", "collect_at_checkout_eur"):
            self.assertIsNone(r[k])
        s = summarize([r, self.calc("10")])
        self.assertEqual(s["total"]["orders"], 1)
        self.assertEqual(s["total"]["incomplete_orders"], 1)
        self.assertEqual(s["total"]["goods_eur"], "10.00")

    def test_duty_precedence(self):
        self.data["tariffs"] = [
            {"hs_code": "6109", "origin": "*", "duty_rate": 10},
            {"hs_code": "6109", "origin": "US", "duty_rate": 11},
            {"hs_code": "610910", "origin": "*", "duty_rate": 12},
            {"hs_code": "610910", "origin": "US", "duty_rate": 13},
        ]
        self.assertEqual(tariff_for(self.data, "61091000", "US"), D(13))
        self.assertEqual(tariff_for(self.data, "61091000", "CN"), D(12))
        self.assertEqual(tariff_for(self.data, "610990", "US"), D(11))
        self.assertIsNone(tariff_for(self.data, "4202", "US"))
        p = {"A": Product("A", hs_code="610910", origin="US")}
        self.assertEqual(self.calc("200", products=p, default_duty_rate=D(50))["duty_eur"], "26.00")
        p["A"].duty_rate = D(0)
        self.assertEqual(self.calc("200", products=p, default_duty_rate=D(50))["duty_eur"], "0.00")
        self.assertEqual(self.calc("200", default_duty_rate=D(5))["duty_eur"], "10.00")

    def test_date_transitions(self):
        cases = [
            ("2026-06-30", "exempt", "0.00", "0.00"),
            ("2026-07-01", "flat", "3.00", "0.00"),
            ("2026-10-31", "flat", "3.00", "0.00"),
            ("2026-11-01", "flat", "3.00", "2.00"),
            ("2028-06-30", "flat", "3.00", "2.00"),
            ("2028-07-01", "normal", "10.00", "2.00"),
        ]
        for day, regime, duty, handling in cases:
            with self.subTest(day=day):
                r = self.calc("100", day=day, default_duty_rate=D(10))
                self.assertEqual((r["duty_regime"], r["duty_eur"], r["handling_fee_eur"]),
                                 (regime, duty, handling))
        self.assertTrue(any("2028" in w for w in self.calc(day="2028-07-01", default_duty_rate=D(1))["warnings"]))
        with self.assertRaises(InputError):
            self.calc(day="2021-06-30")

    def test_use_order_date(self):
        r = self.calc(day="2026-12-31", use_order_date=True, order_kw={"day": date(2026, 6, 1)})
        self.assertEqual(r["duty_eur"], "0.00")
        with self.assertRaises(InputError):
            self.calc(use_order_date=True)

    def test_ioss_exclusions(self):
        for kw in ({"excise": True}, {"b2b": True}):
            r = self.calc(order_kw=kw, ioss=True)
            self.assertFalse(r["ioss_eligible"])
            self.assertFalse(r["ioss_used"])
        p = {"A": Product("A", hs_code="610910", excise=True)}
        self.assertFalse(self.calc(products=p)["ioss_eligible"])

    def test_ioss_absorbed_charges(self):
        charged = self.calc("100", ioss=True)
        self.assertEqual(charged["vat_base_eur"], "105.00")
        absorbed = self.calc("100", ioss=True, absorb_customs=True)
        self.assertEqual(absorbed["vat_base_eur"], "100.00")
        self.assertEqual(absorbed["vat_eur"], "19.00")
        self.assertEqual(absorbed["collect_at_checkout_eur"], "19.00")
        self.assertEqual(absorbed["landed_cost_eur"], "124.00")
        standard = self.calc("100", absorb_customs=True)
        self.assertEqual(standard["vat_base_eur"], "105.00")
        self.assertEqual(standard["collect_at_checkout_eur"], "19.95")

    def test_ddu(self):
        r = self.calc("100", mode="ddu", carrier_fee=D("4"))
        self.assertEqual(r["collect_at_checkout_eur"], "0.00")
        self.assertEqual(r["customer_at_delivery_eur"], "28.95")
        self.assertIn("DDU", r["note"])
        i = self.calc("100", mode="ddu", ioss=True)
        self.assertEqual(i["collect_at_checkout_eur"], "19.95")
        self.assertEqual(i["customer_at_delivery_eur"], "5.00")

    def test_preferential(self):
        lines = [Line("A", "A", 1, D("40")), Line("B", "B", 1, D("40"))]
        p = {"A": Product("A", hs_code="6109100000", preferential=True, duty_rate=D(0)),
             "B": Product("B", hs_code="4202220000", duty_rate=D(8))}
        r = self.calc(lines=lines, products=p)
        self.assertEqual(r["duty_regime"], "mixed")
        self.assertEqual(r["duty_eur"], "3.00")
        self.assertEqual(r["handling_fee_eur"], "4.00")
        i = self.calc(lines=lines, products=p, ioss=True)
        self.assertEqual(i["duty_regime"], "flat")
        self.assertEqual(i["duty_eur"], "6.00")

    def test_currency_conversion(self):
        fx = build_exchange(["USD=0.8"])
        r = self.calc("100", cur="USD", fx=fx, shipping="10")
        self.assertEqual(r["goods_eur"], "80.00")
        self.assertEqual(r["shipping_eur"], "8.00")
        # VAT = (80 + 8 + 3 + 2) * .19 = 17.67
        self.assertEqual(r["collect_at_checkout_eur"], "22.67")
        self.assertEqual(r["collect_at_checkout_order_currency"], "28.34")
        with self.assertRaises(InputError):
            self.calc(cur="USD")

    def test_converted_threshold(self):
        fx = build_exchange(["USD=0.8"])
        self.assertTrue(self.calc("187.50", cur="USD", fx=fx)["ioss_eligible"])
        self.assertFalse(self.calc("187.51", cur="USD", fx=fx, default_duty_rate=D(0))["ioss_eligible"])

    def test_bare_exchange_rejects_multiple_currencies(self):
        fx = build_exchange(["0.9"])
        self.assertEqual(fx.rate("USD"), D("0.9"))
        self.assertEqual(fx.rate("EUR"), D(1))
        with self.assertRaises(InputError):
            fx.rate("GBP")

    def test_exchange_validation_and_override(self):
        path = str(ROOT / "examples" / "exchange.json")
        self.assertEqual(build_exchange(path=path).rate("USD"), D("0.90"))
        self.assertEqual(build_exchange(["USD=0.85"], path).rate("USD"), D("0.85"))
        for bad in (["0"], ["-1"], ["USD=abc"], ["USD=1", "USD=2"], ["0.9", "USD=1"], ["EUR=2"]):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                build_exchange(bad)

    def test_custom_values(self):
        p = {"A": Product("A", hs_code="610910", customs_value=D("90"), currency="USD", duty_rate=D(10))}
        r = self.calc(lines=[Line("A", "A", 2, D("50"))], products=p, fx=build_exchange(["USD=0.9"]))
        self.assertEqual(r["goods_eur"], "100.00")
        self.assertEqual(r["customs_goods_eur"], "162.00")
        self.assertEqual(r["duty_eur"], "16.20")
        p["A"].customs_value = D("40")
        p["A"].currency = ""
        low = self.calc("100", products=p)
        self.assertEqual(low["customs_goods_eur"], "40.00")
        self.assertEqual(low["vat_base_eur"], "105.00")

    def test_mixed_vat(self):
        lines = [Line("A", "A", 1, D("60")), Line("B", "B", 1, D("40"))]
        p = {"A": Product("A", hs_code="490199", vat_rates={"DE": D(7)}),
             "B": Product("B", hs_code="610910", vat_rates={"FR": D("5.5")})}
        r = self.calc(lines=lines, products=p, day="2026-06-01")
        self.assertEqual([b["rate_percent"] for b in r["vat_breakdown"]], ["7", "19"])
        self.assertEqual(r["vat_eur"], "11.80")

    def test_inclusive_prices(self):
        r = self.calc("119", shipping="11.90", prices_include_vat=True, day="2026-06-01")
        self.assertEqual(r["goods_eur"], "100.00")
        self.assertEqual(r["shipping_eur"], "10.00")
        self.assertEqual(r["vat_eur"], "20.90")
        self.assertEqual(r["already_paid_vat_eur"], "20.90")
        self.assertEqual(r["collect_at_checkout_eur"], "0.00")
        current = self.calc("119", prices_include_vat=True)
        self.assertEqual(current["collect_at_checkout_eur"], "5.95")

    def test_recorded_tax(self):
        r = self.calc("100", order_kw={"recorded_tax": D("19")})
        self.assertTrue(any("already records tax" in w for w in r["warnings"]))
        d = self.calc("100", order_kw={"recorded_tax": D("19")}, deduct_recorded_tax=True)
        self.assertEqual(D(r["collect_at_checkout_eur"]) - D(d["collect_at_checkout_eur"]), D(19))
        big = self.calc("100", order_kw={"recorded_tax": D("500")}, deduct_recorded_tax=True)
        self.assertEqual(big["collect_at_checkout_eur"], "5.00")

    def test_zero_value(self):
        r = self.calc("0", shipping="10")
        self.assertEqual(r["duty_eur"], "3.00")
        self.assertEqual(r["vat_base_eur"], "15.00")

    def test_rounding_half_up(self):
        self.data["countries"]["DE"]["standard_vat"] = 10
        r = self.calc("10.05", day="2026-06-01")
        self.assertEqual(r["vat_eur"], "1.01")

    def test_all_country_rates(self):
        self.assertEqual(len(self.data["countries"]), 27)
        for code, c in self.data["countries"].items():
            with self.subTest(code=code):
                r = self.calc("100", dest=code, day="2026-06-01")
                self.assertEqual(D(r["vat_eur"]), D(str(c["standard_vat"])))
        self.assertEqual(self.calc(dest="GR")["country"], "EL")
        with self.assertRaises(InputError):
            self.calc(dest="GB")

    def test_checkout_split_and_currency(self):
        o = Options(day=date(2026, 12, 31), default_duty_rate=D(10))
        rows, _ = checkout_rows(self.data, Exchange(), "EUR", ["100", "200"], countries=["DE"],
                                categories=2, options=o, shipping=D(5))
        self.assertEqual([(r["min_goods"], r["max_goods"]) for r in rows],
                         [("0.00", "100.00"), ("100.01", "150.00"), ("150.01", "200.00")])
        self.assertEqual([r["duty_eur"] for r in rows], ["6.00", "6.00", "20.50"])
        usd, _ = checkout_rows(self.data, build_exchange(["0.8"]), "USD", ["100", "200"],
                               countries=["FR"], options=o)
        self.assertEqual([r["max_goods"] for r in usd], ["100.00", "187.50", "200.00"])
        self.assertTrue(usd[1]["ioss_eligible"])
        self.assertFalse(usd[2]["ioss_eligible"])

    def test_checkout_invalid(self):
        for bands in ([], ["0"], ["50", "20"], ["10", "10"], ["1.001"]):
            with self.subTest(bands=bands), self.assertRaises(InputError):
                checkout_rows(self.data, Exchange(), "EUR", bands, options=Options(day=date(2026, 12, 31)))


if __name__ == "__main__":
    unittest.main()
