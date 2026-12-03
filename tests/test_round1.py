"""Round 1 tests: item alias, cost and value, re-lot detection, item tolerance."""
import csv
import os
import unittest
from decimal import Decimal

from inventory_reconciler import report
from inventory_reconciler.engine import Params, money, reconcile, tolerance
from tests.helpers import OLD, rules_of, wadj, wst
from tests.helpers2 import cli, finds, run2

ERP_T = "2026-03-02T06:00:00Z"


def est(item, qty, lot="L1", wh="W1"):
    return [item, wh, lot, qty, "EA", ERP_T]


def eadj(i, item, delta, ref="R1", t=OLD):
    return [i, item, "W1", "L1", delta, "EA", "X", t, ref]


class AliasTests(unittest.TestCase):
    def test_alias_merges_missing_key(self):
        files = dict(wms=[wst("OLD-1", 10)], erp=[est("DEMO-1", 10)])
        base = run2(**files)
        self.assertEqual(rules_of(base), ["REC001", "REC002"])
        res = run2(extra={"alias": [["OLD-1", "DEMO-1", "wms"]]}, **files)
        self.assertEqual(rules_of(res), ["REC011"])

    def test_source_limits_one_side(self):
        files = dict(wms=[wst("OLD-1", 10)], erp=[est("DEMO-1", 10)])
        res = run2(extra={"alias": [["OLD-1", "DEMO-1", "erp"]]}, **files)
        self.assertEqual(rules_of(res), ["REC001", "REC002"])
        res = run2(extra={"alias": [["OLD-1", "DEMO-1", ""]]}, **files)
        self.assertEqual(rules_of(res), ["REC011"])

    def test_rows_sum_after_alias(self):
        res = run2(wms=[wst("OLD-1", 6), wst("DEMO-1", 4)], erp=[est("DEMO-1", 10)],
                   extra={"alias": [["old-1 ", "demo-1", "wms"]]})
        self.assertEqual(rules_of(res), ["REC011"])
        self.assertEqual(len(res["keys"]), 1)
        self.assertEqual(res["keys"][0]["w"], Decimal(10))

    def test_chain_exits_2(self):
        code, _, err, _ = cli(wms=[wst("A", 1)], erp=[est("C", 1)],
                              extra={"alias": [["A", "B", "both"], ["B", "C", "both"]]})
        self.assertEqual(code, 2)
        self.assertIn("chain", err)

    def test_duplicate_alias_exits_2(self):
        code, _, err, _ = cli(wms=[wst("A", 1)], erp=[est("B", 1)],
                              extra={"alias": [["A", "B", "wms"], ["A", "C", "both"]]})
        self.assertEqual(code, 2)
        self.assertIn("two items", err)

    def test_blank_alias_exits_2(self):
        code, _, err, _ = cli(wms=[wst("A", 1)], erp=[est("B", 1)],
                              extra={"alias": [["", "B", "both"]]})
        self.assertEqual(code, 2)
        self.assertIn("blank", err)

    def test_rec011_text(self):
        res = run2(wms=[wst("OLD-1", 10)], erp=[est("DEMO-1", 10)],
                   extra={"alias": [["OLD-1", "DEMO-1", "wms"]]})
        (f,) = finds(res, "REC011")
        self.assertEqual(f["message"], "alias OLD-1 applied on WMS")
        self.assertEqual((f["severity"], f["item"]), ("info", "DEMO-1"))
        self.assertEqual(res["exit_code"], 0)

    def test_no_file_gives_old_result(self):
        files = dict(wms=[wst("OLD-1", 10)], erp=[est("DEMO-1", 10)])
        res = run2(**files)
        self.assertNotIn("REC011", res["active_rules"])
        self.assertEqual(res["counts"], {"REC001": 1, "REC002": 1})
        self.assertEqual(res["exit_code"], 1)

    def test_adjustment_rows_are_aliased(self):
        files = dict(wms=[wst("OLD-1", 100)], erp=[est("DEMO-1", 100)],
                     wms_adj=[wadj("A1", "OLD-1", 10)], erp_adj=[eadj("T1", "DEMO-1", 10)])
        self.assertEqual(rules_of(run2(**files)), ["REC001", "REC002", "REC007", "REC007"])
        res = run2(extra={"alias": [["OLD-1", "DEMO-1", "wms"]]}, **files)
        self.assertEqual(rules_of(res), ["REC011"])


class CostTests(unittest.TestCase):
    FILES = dict(wms=[wst("A", 120), wst("B", 112), wst("C", 30)],
                 erp=[est("A", 100), est("B", 100)])

    def cost_run(self, rows, **kw):
        return run2(extra={"cost": rows}, **{**self.FILES, **kw})

    def test_worked_examples(self):
        res = self.cost_run([["A", "2.5", "USD"], ["B", "0.125", "USD"], ["C", "2", "USD"]])
        by_item = {f["item"]: f for f in finds(res, "REC003")}
        self.assertEqual(Decimal(by_item["A"]["value"]), Decimal("50"))
        self.assertEqual(Decimal(by_item["B"]["value"]), Decimal("1.5"))
        out = os.path.join(os.path.dirname(res["db_path"]))
        report.write_reports(res, out, "csv")
        with open(os.path.join(out, "findings.csv"), encoding="utf-8") as f:
            rows = {r["item"]: r for r in csv.DictReader(f) if r["rule"] == "REC003"}
        self.assertEqual(rows["A"]["value"], "50.00")
        self.assertEqual(rows["B"]["value"], "1.50")
        self.assertEqual(rows["B"]["unit_cost"], "0.125")

    def test_rec001_value(self):
        res = self.cost_run([["A", "1", ""], ["B", "1", ""], ["C", "2", ""]])
        (f,) = finds(res, "REC001")
        self.assertEqual(Decimal(f["value"]), Decimal(60))
        self.assertEqual(res["cost"]["total"], Decimal(60 + 20 + 12))

    def test_rec012_once_per_item_and_left_out(self):
        res = self.cost_run([["A", "1", ""]], wms=[wst("B", 112), wst("B", 5, lot="L2"),
                                                    wst("A", 120)])
        recs = finds(res, "REC012")
        self.assertEqual([f["item"] for f in recs], ["B"])
        self.assertEqual(recs[0]["severity"], "low")
        self.assertEqual(recs[0]["value"], "")
        self.assertEqual(res["cost"]["total"], Decimal(20))

    def test_mixed_currency_exits_2(self):
        code, _, err, _ = cli(extra={"cost": [["A", "1", "USD"], ["B", "1", "EUR"]]},
                              **self.FILES)
        self.assertEqual(code, 2)
        self.assertIn("currency", err)

    def test_negative_cost_exits_2(self):
        code, _, err, _ = cli(extra={"cost": [["A", "-1", ""]]}, **self.FILES)
        self.assertEqual(code, 2)
        self.assertIn("cost", err)

    def test_no_option_keeps_columns(self):
        res = run2(**self.FILES)
        out = os.path.dirname(res["db_path"])
        report.write_reports(res, out, "all")
        with open(os.path.join(out, "findings.csv"), encoding="utf-8") as f:
            self.assertEqual(next(csv.reader(f)), report.FIELDS)
        self.assertNotIn("value", res["findings"][0])
        self.assertNotIn("Value:", report.summary_text(res, []))
        self.assertNotIn("REC012", report.rule_table(res))

    def test_value_line_and_top_list_sort_by_value(self):
        res = self.cost_run([["A", "1", "USD"], ["B", "10", "USD"], ["C", "1", "USD"]])
        text = report.summary_text(res, [])
        self.assertIn("Value: total 170.00, explained 0.00, pending 0.00, "
                      "unexplained 140.00 USD", text)
        self.assertEqual(report.top_unexplained(res, 5)[0]["key"][0], "B")

    def test_money_rounds_half_up(self):
        self.assertEqual(money(Decimal("0.125")), "0.13")
        self.assertEqual(money(Decimal("1.5")), "1.50")


class LotRollupTests(unittest.TestCase):
    ON = Params(lot_rollup=True)

    def lots(self, w, e, params=ON):
        return run2(wms=[wst("X", q, lot=lot) for lot, q in w],
                    erp=[est("X", q, lot=lot) for lot, q in e], params=params)

    def test_worked_example(self):
        res = self.lots([("L01", 100), ("L02", 20)], [("L01", 60), ("L02", 60)])
        (f,) = finds(res, "REC013")
        self.assertEqual(f["severity"], "medium")
        self.assertEqual(f["status"], "RELOT_SUSPECTED")
        self.assertIn("L01 +40", f["message"])
        self.assertIn("L02 -40", f["message"])
        self.assertEqual(len(finds(res, "REC003")), 2)

    def test_same_sign_does_not_fire(self):
        res = self.lots([("L01", 100), ("L02", 100)], [("L01", 60), ("L02", 60)])
        self.assertEqual(finds(res, "REC013"), [])

    def test_rec001_plus_rec002_pair(self):
        res = run2(wms=[wst("X", 50, lot="L01")], erp=[est("X", 50, lot="L02")],
                   params=self.ON)
        self.assertEqual(len(finds(res, "REC013")), 1)
        self.assertEqual(len(finds(res, "REC001")), 1)
        self.assertEqual(len(finds(res, "REC002")), 1)

    def test_sum_outside_tolerance(self):
        res = self.lots([("L01", 100), ("L02", 20)], [("L01", 60), ("L02", 40)])
        self.assertEqual(finds(res, "REC013"), [])

    def test_off_by_default(self):
        res = self.lots([("L01", 100), ("L02", 20)], [("L01", 60), ("L02", 60)],
                        params=Params())
        self.assertEqual(finds(res, "REC013"), [])
        self.assertNotIn("REC013", report.rule_table(res))

    def test_rec013_is_blocking(self):
        res = self.lots([("L01", 100), ("L02", 20)], [("L01", 60), ("L02", 60)])
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual(res["counts"]["REC013"], 1)
        self.assertIn("REC013", report.rule_table(res))


class ItemToleranceTests(unittest.TestCase):
    def test_override_widens_and_silences(self):
        files = dict(wms=[wst("DEMO-1", 1010)], erp=[est("DEMO-1", 1000)])
        self.assertEqual(rules_of(run2(**files)), ["REC003"])
        res = run2(extra={"tol_overrides": [["DEMO-1", "0.02", ""]]}, **files)
        self.assertEqual(rules_of(res), [])

    def test_override_narrows_and_fires(self):
        files = dict(wms=[wst("DEMO-1", 101)], erp=[est("DEMO-1", 100)])
        self.assertEqual(rules_of(run2(**files)), [])
        res = run2(extra={"tol_overrides": [["DEMO-1", "0", "0"]]}, **files)
        (f,) = finds(res, "REC003")
        self.assertTrue(f["message"].endswith("(item tolerance)"))

    def test_blank_cell_falls_back(self):
        files = dict(wms=[wst("DEMO-1", 1000)], erp=[est("DEMO-1", 995)])
        res = run2(extra={"tol_overrides": [["DEMO-1", "", "3"]]}, **files)
        self.assertEqual(rules_of(res), [])          # pct 0.005 stays: tolerance 5
        self.assertEqual(res["keys"][0]["tol"], Decimal(5))

    def test_bad_number_exits_2(self):
        code, _, err, _ = cli(wms=[wst("DEMO-1", 1)], erp=[est("DEMO-1", 1)],
                              extra={"tol_overrides": [["DEMO-1", "abc", ""]]})
        self.assertEqual(code, 2)
        self.assertIn("bad number", err)

    def test_three_argument_call_unchanged(self):
        p = Params()
        self.assertEqual(tolerance(Decimal(1000), Decimal(0), p), Decimal(5))
        self.assertEqual(tolerance(Decimal(10), Decimal(0), p), Decimal(1))
        p = Params(tol_overrides={"X": (Decimal("0.1"), None)})
        self.assertEqual(tolerance(Decimal(100), Decimal(0), p), Decimal(1))
        self.assertEqual(tolerance(Decimal(100), Decimal(0), p, "X"), Decimal(10))

    def test_adjustment_match_uses_item_tolerance(self):
        files = dict(wms=[wst("DEMO-1", 100)], erp=[est("DEMO-1", 100)],
                     wms_adj=[wadj("A1", "DEMO-1", 10)], erp_adj=[eadj("T1", "DEMO-1", 14)])
        self.assertEqual(rules_of(run2(**files)), ["REC007", "REC007"])
        res = run2(extra={"tol_overrides": [["DEMO-1", "", "5"]]}, **files)
        self.assertEqual(rules_of(res), [])


class ExtendedSampleTests(unittest.TestCase):
    def test_extended_demo_counts_match_planted(self):
        import tempfile
        from inventory_reconciler.sample import generate
        tmp = tempfile.mkdtemp()
        planted = generate(tmp, 42, extended=True)
        names = {"wms_stock": "wms_stock.csv", "erp_stock": "erp_stock.csv",
                 "wms_adj": "wms_adj.csv", "erp_adj": "erp_adj.csv",
                 "uom": "uom_factors.csv", "alias": "alias.csv", "cost": "cost.csv",
                 "tol_overrides": "tol_overrides.csv"}
        paths = {k: os.path.join(tmp, v) for k, v in names.items()}
        res = reconcile(paths, os.path.join(tmp, "out"), Params(lot_rollup=True))
        want = dict(planted["rules"])
        for rule, n in planted["extended"]["rules"].items():
            want[rule] = want.get(rule, 0) + n
        self.assertEqual(res["counts"], want)
        base = os.path.join(tmp, "base")
        plain = generate(base, 42)
        self.assertEqual(plain["rules"], planted["rules"])
        self.assertNotIn("extended", plain)

    def test_generate_sample_extended_flag(self):
        import tempfile
        from inventory_reconciler.cli import main
        tmp = tempfile.mkdtemp()
        self.assertEqual(main(["generate-sample", "--out", tmp, "--extended"]), 0)
        for name in ("alias.csv", "cost.csv", "tol_overrides.csv"):
            self.assertTrue(os.path.exists(os.path.join(tmp, name)))


if __name__ == "__main__":
    unittest.main()
