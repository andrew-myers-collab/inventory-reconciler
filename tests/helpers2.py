"""Helpers for the round 1 tests: fixtures with the optional input files."""
import contextlib
import io
import os
import tempfile

from inventory_reconciler.cli import main
from inventory_reconciler.engine import Params, reconcile
from tests.helpers import HEAD, write_csv

EXTRA_HEAD = {
    "alias": ["alias", "item", "source"],
    "cost": ["item", "unit_cost_base", "currency"],
    "tol_overrides": ["item", "pct_tol", "abs_tol"],
}
MAIN_FILES = ("wms_stock", "erp_stock", "wms_adj", "erp_adj", "uom")


def write_all(wms=(), erp=(), wms_adj=(), erp_adj=(), uom=(("DEMO-1", "CS", "12"),),
              extra=None):
    """Write the fixture files. extra maps alias, cost, or tol_overrides to rows."""
    tmp = tempfile.mkdtemp()
    paths = {}
    for name, rows in zip(MAIN_FILES, (wms, erp, wms_adj, erp_adj, uom)):
        paths[name] = write_csv(tmp, name, rows)
    for name, rows in (extra or {}).items():
        paths[name] = write_csv(tmp, name, rows, EXTRA_HEAD[name])
    return tmp, paths


def run2(extra=None, params=None, **files):
    """Run the reconciler on fixtures. Return the result."""
    tmp, paths = write_all(extra=extra, **files)
    return reconcile(paths, os.path.join(tmp, "out"), params or Params())


def cli(extra=None, flags=(), **files):
    """Run the command line. Return (exit code, stdout, stderr, out dir)."""
    tmp, paths = write_all(extra=extra, **files)
    out = os.path.join(tmp, "out")
    args = ["reconcile", "--out", out]
    for name in MAIN_FILES:
        args += ["--" + name.replace("_", "-"), paths[name]]
    flag_for = {"alias": "--alias", "cost": "--cost", "tol_overrides": "--tol-file"}
    for name in (extra or {}):
        args += [flag_for[name], paths[name]]
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        code = main(args + list(flags))
    return code, out_buf.getvalue(), err_buf.getvalue(), out


def finds(result, rule):
    return [f for f in result["findings"] if f["rule"] == rule]
