"""Write the Markdown, CSV, and JSON reports and build the console summary."""
import csv
import json
import os
from decimal import Decimal

from .engine import RULE_NAMES, key_text, show

FIELDS = ["rule", "name", "severity", "item", "warehouse", "lot", "status",
          "wms_qty", "erp_qty", "drift", "explained", "residual", "message"]


def top_unexplained(result, n):
    rows = [k for k in result["keys"] if k["status"] == "UNEXPLAINED"]
    return sorted(rows, key=lambda k: (-abs(k["drift"]), k["key"]))[:n]


def waterfall_line(result):
    wf = result["waterfall"]
    total = sum(wf.values(), Decimal(0))
    return (f"total |drift| {show(total)}, explained {show(wf['EXPLAINED'])}, "
            f"pending {show(wf['EXPLAINED_PENDING'])}, unexplained {show(wf['UNEXPLAINED'])}")


def rule_table(result):
    lines = [f"{'Rule':<8}{'Name':<28}{'Count':>6}"]
    for rule, name in RULE_NAMES.items():
        lines.append(f"{rule:<8}{name:<28}{result['counts'].get(rule, 0):>6}")
    return "\n".join(lines)


def header(result):
    p, a = result["params"], result["asof"]
    return (f"Warehouses: {', '.join(result['warehouses'])}\n"
            f"as_of WMS {a['wms'] and a['wms'].strftime('%Y-%m-%dT%H:%M:%SZ')}, "
            f"ERP {a['erp'] and a['erp'].strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
            f"Tolerance: pct {p.pct_tol}, abs {p.abs_tol}, "
            f"skew {p.skew_hours} h, grace {p.grace_hours} h")


def summary_text(result, files):
    top = top_unexplained(result, 5)
    lines = [header(result), "", rule_table(result), "", waterfall_line(result), "",
             "Top 5 UNEXPLAINED keys:"]
    for k in top:
        lines.append(f"  {key_text(k['key'])}: WMS {show(k['w'])}, "
                     f"ERP {show(k['e'])}, drift {show(k['drift'])}")
    if not top:
        lines.append("  none")
    lines += ["", "Files written:"] + [f"  {f}" for f in files]
    return "\n".join(lines)


def write_reports(result, out_dir, fmt="all"):
    files = [result["db_path"]]
    findings = result["findings"]
    if fmt in ("csv", "all"):
        path = os.path.join(out_dir, "findings.csv")
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
            w.writeheader()
            w.writerows(findings)
        files.append(path)
    if fmt in ("json", "all"):
        path = os.path.join(out_dir, "findings.json")
        doc = {"counts": result["counts"], "statuses": result["statuses"],
               "exit_code": result["exit_code"], "findings": findings}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
        files.append(path)
    if fmt in ("md", "all"):
        path = os.path.join(out_dir, "report.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(markdown(result))
        files.append(path)
    return files


def markdown(result):
    wf = result["waterfall"]
    out = ["# Inventory reconciliation report", "", "```", header(result), "```", "",
           "## Summary by rule", "", "| Rule | Name | Count |", "|---|---|---|"]
    for rule, name in RULE_NAMES.items():
        out.append(f"| {rule} | {name} | {result['counts'].get(rule, 0)} |")
    out += ["", "## Drift waterfall", "", "| Status | Total abs drift |", "|---|---|"]
    for status, value in wf.items():
        out.append(f"| {status} | {show(value)} |")
    out += ["", waterfall_line(result), "",
            "REC005 keys are not in the waterfall. They show a suspected UoM scale error.",
            "", "## Top 10 UNEXPLAINED", "",
            "| Key | WMS | ERP | Drift | Residual |", "|---|---|---|---|---|"]
    for k in top_unexplained(result, 10):
        out.append(f"| {key_text(k['key'])} | {show(k['w'])} | {show(k['e'])} | "
                   f"{show(k['drift'])} | {show(k['residual'])} |")
    out += ["", "## Key table", "",
            "| Key | WMS | ERP | Drift | Tol | Status | Rules |", "|---|---|---|---|---|---|---|"]
    for k in result["keys"]:
        out.append(f"| {key_text(k['key'])} | {show(k['w'])} | {show(k['e'])} | "
                   f"{show(k['drift'])} | {show(k['tol'])} | {k['status']} | "
                   f"{', '.join(k['rules'])} |")
    return "\n".join(out) + "\n"
