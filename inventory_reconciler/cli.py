"""Command line entry point."""
import argparse
import os
import sys
from decimal import Decimal, InvalidOperation

from .engine import Params, reconcile
from .loader import InputError
from .report import summary_text, write_reports
from .sample import generate


def _dec(text):
    try:
        return Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"bad number '{text}'")


def build_parser():
    p = argparse.ArgumentParser(prog="inventory_reconciler")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("generate-sample", help="write synthetic sample files")
    g.add_argument("--out", required=True)
    g.add_argument("--seed", type=int, default=42)
    r = sub.add_parser("reconcile", help="compare WMS and ERP stock")
    for name in ("wms-stock", "erp-stock", "wms-adj", "erp-adj", "uom"):
        r.add_argument(f"--{name}", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--pct-tol", type=_dec, default=Decimal("0.005"))
    r.add_argument("--abs-tol", type=_dec, default=Decimal("1"))
    r.add_argument("--skew-hours", type=_dec, default=Decimal("6"))
    r.add_argument("--grace-hours", type=_dec, default=Decimal("24"))
    r.add_argument("--format", choices=["md", "csv", "json", "all"], default="all")
    sub.add_parser("demo", help="generate sample data, reconcile, print a summary")
    return p


def run_reconcile(args_paths, out, params, fmt):
    result = reconcile(args_paths, out, params)
    files = write_reports(result, out, fmt)
    return result, files


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "generate-sample":
            generate(args.out, args.seed)
            print(f"wrote sample files to {args.out}")
            return 0
        if args.command == "demo":
            data = os.path.join("demo_out", "data")
            generate(data, 42)
            paths = {"wms_stock": "wms_stock.csv", "erp_stock": "erp_stock.csv",
                     "wms_adj": "wms_adj.csv", "erp_adj": "erp_adj.csv",
                     "uom": "uom_factors.csv"}
            paths = {k: os.path.join(data, v) for k, v in paths.items()}
            result, files = run_reconcile(paths, "demo_out", Params(), "all")
            print(summary_text(result, files))
            print(f"\nexit code {result['exit_code']}")
            return result["exit_code"]
        paths = {"wms_stock": args.wms_stock, "erp_stock": args.erp_stock,
                 "wms_adj": args.wms_adj, "erp_adj": args.erp_adj, "uom": args.uom}
        params = Params(args.pct_tol, args.abs_tol, args.skew_hours, args.grace_hours)
        result, files = run_reconcile(paths, args.out, params, args.format)
        print(summary_text(result, files))
        return result["exit_code"]
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
