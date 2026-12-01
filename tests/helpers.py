"""Test helpers: build small CSV fixtures and run the reconciler."""
import csv
import os
import tempfile

from inventory_reconciler.engine import Params, reconcile

WMS_T = "2026-03-02T06:00:00Z"
ERP_T = "2026-03-02T06:00:00Z"
OLD = "2026-02-27T06:00:00Z"

HEAD = {
    "wms_stock": ["sku", "warehouse", "lot", "qty", "uom", "as_of"],
    "erp_stock": ["item", "warehouse", "lot", "qty", "uom", "as_of"],
    "wms_adj": ["adj_id", "sku", "warehouse", "lot", "qty_delta", "uom",
                "reason", "posted_at", "ref"],
    "erp_adj": ["txn_id", "item", "warehouse", "lot", "qty_delta", "uom",
                "reason_code", "posted_at", "ref"],
    "uom": ["item", "uom", "base_per_uom"],
}


def write_csv(path, name, rows, header=None):
    with open(os.path.join(path, name + ".csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header or HEAD[name])
        w.writerows(rows)
    return os.path.join(path, name + ".csv")


def wst(item, qty, uom="EA", wh="W1", lot="L1", t=WMS_T):
    return [item, wh, lot, qty, uom, t]


def wadj(i, item, delta, t=OLD, ref="R1", wh="W1", lot="L1", uom="EA"):
    return [i, item, wh, lot, delta, uom, "X", t, ref]


def run(wms=(), erp=(), wms_adj=(), erp_adj=(), uom=(("DEMO-1", "CS", "12"),),
        params=None, out=None, headers=None):
    """Write the fixture files and return the reconcile result."""
    tmp = tempfile.mkdtemp()
    headers = headers or {}
    paths = {}
    for name, rows in (("wms_stock", wms), ("erp_stock", erp), ("wms_adj", wms_adj),
                       ("erp_adj", erp_adj), ("uom", uom)):
        paths[name] = write_csv(tmp, name, rows, headers.get(name))
    return reconcile(paths, out or os.path.join(tmp, "out"), params or Params())


def rules_of(result, key_item=None):
    return sorted(f["rule"] for f in result["findings"]
                  if key_item is None or f["item"] == key_item)
