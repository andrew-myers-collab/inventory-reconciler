import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal

from inventory_reconciler.cli import main
from inventory_reconciler.engine import Params, severity, show, tolerance
from inventory_reconciler.loader import InputError
from inventory_reconciler.sample import generate

from tests.helpers import (ERP_T, HEAD, OLD, WMS_T, rules_of, run, wadj, wst,
                           write_csv)

D = Decimal


def quiet(argv):
    """Run main() with output captured. Return (code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def erp(item, qty, uom="EA", wh="W1", lot="L1", t=ERP_T):
    return [item, wh, lot, qty, uom, t]


class LoaderTests(unittest.TestCase):
    def test_missing_column_exits_2(self):
        tmp = tempfile.mkdtemp()
        paths = {n: write_csv(tmp, n, []) for n in HEAD}
        write_csv(tmp, "wms_stock", [], ["sku", "warehouse", "lot", "qty", "uom"])
        code, _, err = quiet(["reconcile", "--wms-stock", paths["wms_stock"],
                              "--erp-stock", paths["erp_stock"], "--wms-adj", paths["wms_adj"],
                              "--erp-adj", paths["erp_adj"], "--uom", paths["uom"],
                              "--out", os.path.join(tmp, "o")])
        self.assertEqual(code, 2)
        self.assertIn("error: ", err)
        self.assertIn("as_of", err)

    def test_missing_file_exits_2(self):
        code, _, err = quiet(["reconcile", "--wms-stock", "nope1.csv", "--erp-stock", "nope2.csv",
                              "--wms-adj", "n3.csv", "--erp-adj", "n4.csv", "--uom", "n5.csv",
                              "--out", tempfile.mkdtemp()])
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error: "))

    def test_bad_decimal_exits_2(self):
        with self.assertRaises(InputError):
            run(wms=[wst("DEMO-1", "abc")])
        with self.assertRaises(InputError):
            run(wms=[wst("DEMO-1", "NaN")])

    def test_blank_lot_key(self):
        r = run(wms=[wst("DEMO-1", "5", lot="")], erp=[erp("DEMO-1", "5", lot=" ")])
        self.assertEqual(len(r["keys"]), 1)
        self.assertEqual(r["keys"][0]["key"], ("DEMO-1", "W1", ""))

    def test_keys_trimmed_and_uppercased(self):
        r = run(wms=[wst(" demo-1 ", "5", wh=" w1 ")], erp=[erp("DEMO-1", "5")])
        self.assertEqual(len(r["keys"]), 1)
        self.assertNotIn("REC001", rules_of(r))

    def test_duplicate_rows_summed(self):
        r = run(wms=[wst("DEMO-1", "5"), wst("DEMO-1", "7")], erp=[erp("DEMO-1", "12")])
        self.assertEqual(r["keys"][0]["w"], D(12))
        self.assertEqual(rules_of(r), [])

    def test_decimal_quantity_is_exact(self):
        r = run(wms=[wst("DEMO-1", "0.1"), wst("DEMO-1", "0.2")], erp=[erp("DEMO-1", "0.3")])
        self.assertEqual(r["keys"][0]["drift"], D(0))


class UnitTests(unittest.TestCase):
    def test_cs_converts_to_ea(self):
        r = run(wms=[wst("DEMO-1", "5", "CS")], erp=[erp("DEMO-1", "60")])
        self.assertEqual(r["keys"][0]["w"], D(60))

    def test_unknown_uom_fires_rec010(self):
        r = run(wms=[wst("DEMO-1", "5", "PLT")], erp=[erp("DEMO-1", "5", "PLT")])
        self.assertEqual(rules_of(r), ["REC010"])
        self.assertEqual(r["keys"], [])

    def test_ea_needs_no_factor_row(self):
        r = run(wms=[wst("DEMO-1", "5")], erp=[erp("DEMO-1", "5")], uom=())
        self.assertEqual(rules_of(r), [])


class ToleranceTests(unittest.TestCase):
    def test_tol_values(self):
        p = Params()
        self.assertEqual(tolerance(D(1000), D(990), p), D(5))
        self.assertEqual(tolerance(D(10), D(10), p), D(1))

    def test_drift_equal_to_tol_does_not_fire(self):
        r = run(wms=[wst("DEMO-1", "1000")], erp=[erp("DEMO-1", "995")])
        self.assertEqual(rules_of(r), [])

    def test_drift_above_tol_fires(self):
        r = run(wms=[wst("DEMO-1", "1000")], erp=[erp("DEMO-1", "994")])
        self.assertEqual(rules_of(r), ["REC003"])


class SeverityTests(unittest.TestCase):
    def test_high(self):
        self.assertEqual(severity(D(20), D(100), D(80)), "high")

    def test_medium(self):
        self.assertEqual(severity(D(12), D(400), D(388)), "medium")

    def test_low(self):
        self.assertEqual(severity(D(7), D(1000), D(993)), "low")


class RuleTests(unittest.TestCase):
    """One test per rule on a small fixture. DEMO-2 and DEMO-3 are clean filler keys."""

    filler_w = [wst("DEMO-2", "50"), wst("DEMO-3", "70")]
    filler_e = [erp("DEMO-2", "50"), erp("DEMO-3", "70")]

    def test_rec001(self):
        r = run(wms=[wst("DEMO-1", "9")] + self.filler_w, erp=self.filler_e)
        self.assertEqual(rules_of(r), ["REC001"])
        self.assertEqual(r["findings"][0]["severity"], "high")

    def test_rec002(self):
        r = run(wms=self.filler_w, erp=[erp("DEMO-1", "9")] + self.filler_e)
        self.assertEqual(rules_of(r), ["REC002"])

    def test_zero_only_key_is_silent(self):
        r = run(wms=[wst("DEMO-1", "0")] + self.filler_w, erp=self.filler_e)
        self.assertEqual(rules_of(r), [])

    def test_rec003(self):
        r = run(wms=[wst("DEMO-1", "100")] + self.filler_w,
                erp=[erp("DEMO-1", "80")] + self.filler_e)
        self.assertEqual(rules_of(r), ["REC003"])
        self.assertEqual(r["findings"][0]["status"], "UNEXPLAINED")

    def test_rec004(self):
        r = run(wms=[wst("DEMO-1", "5", "CS")] + self.filler_w,
                erp=[erp("DEMO-1", "60")] + self.filler_e)
        self.assertEqual(rules_of(r), ["REC004"])
        self.assertEqual(r["findings"][0]["severity"], "info")
        self.assertEqual(r["exit_code"], 0)

    def test_rec005(self):
        r = run(wms=[wst("DEMO-1", "12")] + self.filler_w,
                erp=[erp("DEMO-1", "144")] + self.filler_e)
        self.assertEqual(rules_of(r), ["REC005"])

    def test_rec006(self):
        r = run(wms=[wst("DEMO-1", "112")] + self.filler_w,
                erp=[erp("DEMO-1", "100")] + self.filler_e,
                wms_adj=[wadj("A1", "DEMO-1", "12"), wadj("A2", "DEMO-1", "12")],
                erp_adj=[["T1", "DEMO-1", "W1", "L1", "12", "EA", "X", OLD, "R1"]])
        self.assertEqual(rules_of(r), ["REC003", "REC006"])

    def test_rec007(self):
        r = run(wms=[wst("DEMO-1", "115")] + self.filler_w,
                erp=[erp("DEMO-1", "100")] + self.filler_e,
                wms_adj=[wadj("A1", "DEMO-1", "15")])
        self.assertEqual(rules_of(r), ["REC003", "REC007"])

    def test_rec008(self):
        r = run(wms=self.filler_w, erp=[erp("DEMO-2", "50", t="2026-03-02T16:00:00Z"),
                                        erp("DEMO-3", "70", t="2026-03-02T16:00:00Z")])
        self.assertEqual(rules_of(r), ["REC008"])
        self.assertEqual(r["findings"][0]["severity"], "low")

    def test_rec009(self):
        r = run(wms=[wst("DEMO-1", "-3")] + self.filler_w,
                erp=[erp("DEMO-1", "-3")] + self.filler_e)
        self.assertEqual(rules_of(r), ["REC009"])

    def test_rec010(self):
        r = run(wms=[wst("DEMO-1", "3", "BOX")] + self.filler_w,
                erp=[erp("DEMO-1", "3", "BOX")] + self.filler_e)
        self.assertEqual(rules_of(r), ["REC010"])


class OrderTests(unittest.TestCase):
    def test_rec005_suppresses_rec003(self):
        r = run(wms=[wst("DEMO-1", "12")], erp=[erp("DEMO-1", "144")])
        self.assertNotIn("REC003", rules_of(r))

    def test_rec006_explains_drift(self):
        r = run(wms=[wst("DEMO-1", "124")], erp=[erp("DEMO-1", "100")],
                wms_adj=[wadj("A1", "DEMO-1", "24"), wadj("A2", "DEMO-1", "24")],
                erp_adj=[["T1", "DEMO-1", "W1", "L1", "24", "EA", "X", OLD, "R1"]])
        f = [x for x in r["findings"] if x["rule"] == "REC003"][0]
        self.assertEqual(f["status"], "EXPLAINED")

    def test_rec007_explains_drift(self):
        r = run(wms=[wst("DEMO-1", "100")], erp=[erp("DEMO-1", "109")],
                erp_adj=[["T1", "DEMO-1", "W1", "L1", "9", "EA", "X", OLD, "R1"]])
        f = [x for x in r["findings"] if x["rule"] == "REC003"][0]
        self.assertEqual(f["status"], "EXPLAINED")

    def test_pending_explains(self):
        r = run(wms=[wst("DEMO-1", "107")], erp=[erp("DEMO-1", "100")],
                wms_adj=[wadj("A1", "DEMO-1", "7", t="2026-03-02T00:00:00Z")])
        self.assertEqual(rules_of(r), ["REC003"])
        self.assertEqual(r["findings"][0]["status"], "EXPLAINED_PENDING")

    def test_leftover_residual_is_unexplained(self):
        r = run(wms=[wst("DEMO-1", "130")], erp=[erp("DEMO-1", "100")],
                wms_adj=[wadj("A1", "DEMO-1", "15")])
        f = [x for x in r["findings"] if x["rule"] == "REC003"][0]
        self.assertEqual(f["status"], "UNEXPLAINED")
        self.assertEqual(f["residual"], "15")


class GraceTests(unittest.TestCase):
    def test_23h_is_pending(self):
        r = run(wms=[wst("DEMO-1", "107")], erp=[erp("DEMO-1", "100")],
                wms_adj=[wadj("A1", "DEMO-1", "7", t="2026-03-01T07:00:00Z")])
        self.assertNotIn("REC007", rules_of(r))

    def test_25h_fires(self):
        r = run(wms=[wst("DEMO-1", "107")], erp=[erp("DEMO-1", "100")],
                wms_adj=[wadj("A1", "DEMO-1", "7", t="2026-03-01T05:00:00Z")])
        self.assertIn("REC007", rules_of(r))

    def test_blank_ref_uses_posted_date(self):
        same_day = [wadj("A1", "DEMO-1", "5", t="2026-02-27T01:00:00Z", ref=""),
                    wadj("A2", "DEMO-1", "5", t="2026-02-27T09:00:00Z", ref="")]
        r = run(wms=[wst("DEMO-1", "50")], erp=[erp("DEMO-1", "50")], wms_adj=same_day)
        self.assertIn("REC006", rules_of(r))
        other_day = [same_day[0], wadj("A2", "DEMO-1", "5", t="2026-02-28T01:00:00Z", ref="")]
        r = run(wms=[wst("DEMO-1", "50")], erp=[erp("DEMO-1", "50")], wms_adj=other_day)
        self.assertNotIn("REC006", rules_of(r))


class SkewTests(unittest.TestCase):
    def test_6h_does_not_fire(self):
        r = run(wms=[wst("DEMO-1", "5")], erp=[erp("DEMO-1", "5", t="2026-03-02T12:00:00Z")])
        self.assertNotIn("REC008", rules_of(r))

    def test_6_1h_fires(self):
        r = run(wms=[wst("DEMO-1", "5")], erp=[erp("DEMO-1", "5", t="2026-03-02T12:06:00Z")])
        self.assertIn("REC008", rules_of(r))
        self.assertIn("6.1 h", r["findings"][0]["message"])


class DisplayTests(unittest.TestCase):
    def test_round_half_up(self):
        self.assertEqual(show(D("0.0005")), "0.001")
        self.assertEqual(show(D("2.5"), "1"), "3")
        self.assertEqual(show(D("60.000")), "60")


class GeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.a = os.path.join(cls.tmp, "a")
        generate(cls.a, 42)
        cls.paths = {k: os.path.join(cls.a, v) for k, v in {
            "wms_stock": "wms_stock.csv", "erp_stock": "erp_stock.csv",
            "wms_adj": "wms_adj.csv", "erp_adj": "erp_adj.csv",
            "uom": "uom_factors.csv"}.items()}
        with open(os.path.join(cls.a, "planted.json"), encoding="utf-8") as f:
            cls.planted = json.load(f)
        from inventory_reconciler.engine import reconcile
        cls.result = reconcile(cls.paths, os.path.join(cls.tmp, "out"))

    def test_same_seed_same_files(self):
        b = os.path.join(self.tmp, "b")
        generate(b, 42)
        for name in os.listdir(self.a):
            with open(os.path.join(self.a, name), "rb") as x, open(os.path.join(b, name), "rb") as y:
                self.assertEqual(x.read(), y.read(), name)

    def test_planted_totals(self):
        self.assertEqual(sum(self.planted["rules"].values()), 53)
        self.assertEqual(self.planted["rules"]["REC003"], sum(self.planted["statuses"].values()))

    def test_sample_has_200_keys_in_total(self):
        def keys(name):
            with open(self.paths[name], encoding="utf-8") as f:
                return {tuple(r.split(",")[:3]) for r in f.read().split("\n")[1:] if r}
        wms, erp_ = keys("wms_stock"), keys("erp_stock")
        self.assertEqual(len(wms | erp_), 200)
        self.assertEqual(len(wms - erp_), 6)
        self.assertEqual(len(erp_ - wms), 4)

    def test_reconcile_counts_equal_planted(self):
        self.assertEqual(self.result["counts"], self.planted["rules"])
        self.assertEqual(self.result["statuses"], self.planted["statuses"])

    def test_db_tables_exist(self):
        import sqlite3
        db = sqlite3.connect(self.result["db_path"])
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.close()
        for t in ("wms_stock", "erp_stock", "wms_adj", "erp_adj", "uom_factors",
                  "key_compare", "finding"):
            self.assertIn(t, names)

    def test_planted_keys_have_no_extra_findings(self):
        # REC010 keys carry no other finding.
        by_key = {}
        for f in self.result["findings"]:
            by_key.setdefault((f["item"], f["warehouse"], f["lot"]), []).append(f["rule"])
        for rules in by_key.values():
            if "REC010" in rules:
                self.assertEqual(rules, ["REC010"])


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        generate(self.data)
        self.argv = ["reconcile", "--out", os.path.join(self.tmp, "out")]
        for opt, f in (("wms-stock", "wms_stock"), ("erp-stock", "erp_stock"),
                       ("wms-adj", "wms_adj"), ("erp-adj", "erp_adj"), ("uom", "uom_factors")):
            self.argv += [f"--{opt}", os.path.join(self.data, f + ".csv")]
        self.out = os.path.join(self.tmp, "out")

    def test_exit_code_1_on_sample(self):
        code, _, _ = quiet(self.argv)
        self.assertEqual(code, 1)

    def test_csv_rows_equal_findings(self):
        quiet(self.argv)
        with open(os.path.join(self.out, "findings.csv"), encoding="utf-8") as f:
            rows = f.read().strip().split("\n")
        with open(os.path.join(self.out, "findings.json"), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(len(rows) - 1, len(doc["findings"]))
        self.assertEqual(len(doc["findings"]), 53)

    def test_markdown_sections(self):
        quiet(self.argv)
        with open(os.path.join(self.out, "report.md"), encoding="utf-8") as f:
            text = f.read()
        for title in ("## Summary by rule", "## Drift waterfall", "## Top 10 UNEXPLAINED",
                      "## Key table"):
            self.assertIn(title, text)

    def test_format_option_limits_files(self):
        quiet(self.argv + ["--format", "json"])
        self.assertTrue(os.path.exists(os.path.join(self.out, "findings.json")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "report.md")))

    def test_exit_code_0_on_clean_data(self):
        clean = os.path.join(self.tmp, "clean")
        r = run(wms=[wst("DEMO-1", "5")], erp=[erp("DEMO-1", "5")], out=clean)
        self.assertEqual(r["exit_code"], 0)

    def test_exit_code_2_on_bad_input(self):
        argv = list(self.argv)
        argv[argv.index("--wms-stock") + 1] = os.path.join(self.tmp, "missing.csv")
        code, _, err = quiet(argv)
        self.assertEqual(code, 2)
        self.assertIn("error: ", err)

    def test_module_runs_as_script(self):
        proc = subprocess.run([sys.executable, "-m", "inventory_reconciler", "generate-sample",
                               "--out", os.path.join(self.tmp, "g")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "g", "planted.json")))


if __name__ == "__main__":
    unittest.main()
