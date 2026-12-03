"""Generate the synthetic sample files and the planted.json answer key."""
import csv
import json
import os
import random

WMS_ASOF = "2026-03-02T06:00:00Z"
ERP_ASOF = "2026-03-02T15:00:00Z"
OLD_WMS = "2026-02-27T06:00:00Z"   # 3 days before the as_of of the files
OLD_ERP = "2026-02-27T15:00:00Z"
PENDING = "2026-03-02T00:00:00Z"   # 6 h before the earlier as_of


def generate(out_dir, seed=42, extended=False):
    rng = random.Random(seed)
    keys = [(f"DEMO-{1001 + i}", w, lot)
            for i in range(50) for w in ("W1", "W2") for lot in ("L01", "L02")]
    rng.shuffle(keys)
    pool = iter(keys)

    def take(n):
        return [next(pool) for _ in range(n)]

    wms, erp, wadj, eadj = [], [], [], []
    counter = {"ref": 0, "w": 0, "e": 0}

    def stock(k, wq, wu, eq, eu):
        if wq is not None:
            wms.append([k[0], k[1], k[2], wq, wu, WMS_ASOF])
        if eq is not None:
            erp.append([k[0], k[1], k[2], eq, eu, ERP_ASOF])

    def adjust(system, k, delta, when, ref):
        if system == "w":
            counter["w"] += 1
            wadj.append([f"A{counter['w']:04d}", k[0], k[1], k[2], delta, "EA",
                         "COUNT", when, ref])
        else:
            counter["e"] += 1
            eadj.append([f"T{counter['e']:04d}", k[0], k[1], k[2], delta, "EA",
                         "ADJ", when, ref])

    def new_ref():
        counter["ref"] += 1
        return f"REF-{counter['ref']:04d}"

    for k in take(147):                       # clean, equal
        q = rng.randint(10, 500)
        stock(k, q, "EA", q, "EA")
    for k in take(10):                        # clean, inside tolerance
        q = rng.randint(1000, 1500)
        stock(k, q, "EA", q + rng.choice([-1, 1]) * rng.randint(1, 4), "EA")
    for k in take(6):                         # REC001
        stock(k, rng.randint(50, 300), "EA", None, None)
    for k in take(4):                         # REC002
        stock(k, None, None, rng.randint(50, 300), "EA")
    for k in take(3):                         # REC010
        q = rng.randint(2, 20)
        stock(k, q, "PLT", q, "PLT")
    for (w, e), k in zip([(100, 80)] * 2 + [(400, 388)] * 3 + [(1000, 993)] * 3, take(8)):
        stock(k, w, "EA", e, "EA")            # unexplained drift
    for delta, k in zip([12, -6, 24], take(3)):   # REC006, WMS double post
        base, ref = rng.randint(100, 300), new_ref()
        stock(k, base + delta, "EA", base, "EA")
        adjust("w", k, delta, OLD_WMS, ref)
        adjust("w", k, delta, OLD_WMS, ref)
        adjust("e", k, delta, OLD_ERP, ref)
    for delta, k in zip([10, -8], take(2)):       # REC006, ERP double post
        base, ref = rng.randint(100, 300), new_ref()
        stock(k, base, "EA", base + delta, "EA")
        adjust("e", k, delta, OLD_ERP, ref)
        adjust("e", k, delta, OLD_ERP, ref)
        adjust("w", k, delta, OLD_WMS, ref)
    for delta, k in zip([15, -10], take(2)):      # REC007, WMS-only adjustment
        base = rng.randint(100, 300)
        stock(k, base + delta, "EA", base, "EA")
        adjust("w", k, delta, OLD_WMS, new_ref())
    for delta, k in zip([9, -7], take(2)):        # REC007, ERP-only adjustment
        base = rng.randint(100, 300)
        stock(k, base, "EA", base + delta, "EA")
        adjust("e", k, delta, OLD_ERP, new_ref())
    k1, k2 = take(2)                              # PENDING
    base = rng.randint(100, 300)
    stock(k1, base + 7, "EA", base, "EA")
    adjust("w", k1, 7, PENDING, new_ref())
    base = rng.randint(100, 300)
    stock(k2, base, "EA", base + 5, "EA")
    adjust("e", k2, 5, PENDING, new_ref())
    for k in take(5):                         # REC004
        stock(k, 5, "CS", 60, "EA")
    for k in take(4):                         # REC005
        stock(k, 12, "EA", 144, "EA")
    for k in take(2):                         # REC009
        stock(k, -3, "EA", -3, "EA")

    if extended:
        # Extra rows use item codes DEMO-2001 and up. They never touch the base keys.
        wms += [["DEMO-2001-OLD", "W1", "L01", 40, "EA", WMS_ASOF],      # alias on WMS
                ["DEMO-2002", "W1", "L01", 25, "EA", WMS_ASOF],          # alias on ERP
                ["DEMO-2010", "W1", "L01", 100, "EA", WMS_ASOF],         # drift, no cost row
                ["DEMO-2020", "W1", "L01", 1000, "EA", WMS_ASOF],        # tolerance widened
                ["DEMO-2021", "W1", "L01", 100, "EA", WMS_ASOF],         # tolerance narrowed
                ["DEMO-2030", "W1", "L01", 100, "EA", WMS_ASOF],         # re-lot pair
                ["DEMO-2030", "W1", "L02", 20, "EA", WMS_ASOF],
                ["DEMO-2031", "W1", "L01", 50, "EA", WMS_ASOF]]          # REC001 + REC002 pair
        erp += [["DEMO-2001", "W1", "L01", 40, "EA", ERP_ASOF],
                ["DEMO-2002-LEGACY", "W1", "L01", 25, "EA", ERP_ASOF],
                ["DEMO-2010", "W1", "L01", 80, "EA", ERP_ASOF],
                ["DEMO-2020", "W1", "L01", 1010, "EA", ERP_ASOF],
                ["DEMO-2021", "W1", "L01", 101, "EA", ERP_ASOF],
                ["DEMO-2030", "W1", "L01", 60, "EA", ERP_ASOF],
                ["DEMO-2030", "W1", "L02", 60, "EA", ERP_ASOF],
                ["DEMO-2031", "W1", "L02", 50, "EA", ERP_ASOF]]

    os.makedirs(out_dir, exist_ok=True)

    def write(name, header, rows):
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(header)
            w.writerows(rows)

    write("wms_stock.csv", ["sku", "warehouse", "lot", "qty", "uom", "as_of"], wms)
    write("erp_stock.csv", ["item", "warehouse", "lot", "qty", "uom", "as_of"], erp)
    write("wms_adj.csv", ["adj_id", "sku", "warehouse", "lot", "qty_delta", "uom",
                          "reason", "posted_at", "ref"], wadj)
    write("erp_adj.csv", ["txn_id", "item", "warehouse", "lot", "qty_delta", "uom",
                          "reason_code", "posted_at", "ref"], eadj)
    write("uom_factors.csv", ["item", "uom", "base_per_uom"],
          [[f"DEMO-{1001 + i}", "CS", 12] for i in range(50)])

    if extended:
        write("alias.csv", ["alias", "item", "source"],
              [["DEMO-2001-OLD", "DEMO-2001", "wms"], ["DEMO-2002-LEGACY", "DEMO-2002", "erp"]])
        costs = [[f"DEMO-{1001 + i}", f"{(1 + i % 9) * 0.25}", "USD"] for i in range(50)]
        costs += [[f"DEMO-{n}", "0.125", "USD"]
                  for n in (2001, 2002, 2020, 2021, 2030, 2031)]   # none for DEMO-2010
        write("cost.csv", ["item", "unit_cost_base", "currency"], costs)
        write("tol_overrides.csv", ["item", "pct_tol", "abs_tol"],
              [["DEMO-2020", "0.02", ""], ["DEMO-2021", "0", "0"]])

    planted = {
        "seed": seed,
        "rules": {"REC001": 6, "REC002": 4, "REC003": 19, "REC004": 5, "REC005": 4,
                  "REC006": 5, "REC007": 4, "REC008": 1, "REC009": 2, "REC010": 3},
        "statuses": {"UNEXPLAINED": 8, "EXPLAINED": 9, "EXPLAINED_PENDING": 2},
    }
    if extended:
        # Counts added by the extra rows when all four options are on.
        planted["extended"] = {
            "rules": {"REC001": 1, "REC002": 1, "REC003": 4, "REC011": 2,
                      "REC012": 1, "REC013": 2},
            "statuses": {"UNEXPLAINED": 4},
        }
    with open(os.path.join(out_dir, "planted.json"), "w", encoding="utf-8") as f:
        json.dump(planted, f, indent=2)
    return planted
