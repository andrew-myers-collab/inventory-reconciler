"""Load both systems into SQLite, compare per key, and apply the rules in order."""
import os
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from .loader import load_adj, load_alias, load_cost, load_stock, load_tol, load_uom

RULE_NAMES = {
    "REC001": "WMS only",
    "REC002": "ERP only",
    "REC003": "Drift",
    "REC004": "UoM label differs",
    "REC005": "Suspected UoM scale",
    "REC006": "Double-posted adjustment",
    "REC007": "Unmatched adjustment",
    "REC008": "As-of skew",
    "REC009": "Negative on hand",
    "REC010": "Unknown UoM",
    "REC011": "Item alias applied",
    "REC012": "No cost row",
    "REC013": "Re-lot suspected",
}
BLOCKING = ("high", "medium")
BASE_FIELDS = ["rule", "name", "severity", "item", "warehouse", "lot", "status",
               "wms_qty", "erp_qty", "drift", "explained", "residual", "message"]
VALUE_RULES = ("REC001", "REC002", "REC003", "REC005")


@dataclass
class Params:
    pct_tol: Decimal = Decimal("0.005")
    abs_tol: Decimal = Decimal("1")
    skew_hours: Decimal = Decimal("6")
    grace_hours: Decimal = Decimal("24")
    lot_rollup: bool = False
    tol_overrides: dict = field(default_factory=dict)   # item -> (pct or None, abs or None)


def tolerance(w, e, params, item=None):
    """Tolerance in base units: the larger of abs_tol and the rounded-up percent."""
    pct, absolute = params.pct_tol, params.abs_tol
    over = params.tol_overrides.get(item) if item else None
    if over:
        pct = pct if over[0] is None else over[0]
        absolute = absolute if over[1] is None else over[1]
    top = max(abs(w or Decimal(0)), abs(e or Decimal(0)))
    return max(absolute, (pct * top).to_integral_value(ROUND_CEILING))


def money(value):
    """Money with 2 decimals, half up."""
    return "" if value is None else format(value.quantize(Decimal("0.01"), ROUND_HALF_UP), "f")


def severity(d, w, e):
    top = max(abs(w), abs(e))
    pct = abs(d) / top
    if pct >= Decimal("0.05"):
        return "high"
    if pct >= Decimal("0.01"):
        return "medium"
    return "low"


def show(value, places="0.001"):
    """Round half up for display. Stored values stay exact."""
    if value is None:
        return ""
    text = format(value.quantize(Decimal(places), rounding=ROUND_HALF_UP), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def exact(value):
    return "" if value is None else format(value, "f")


def key_text(key):
    return "/".join(p if p else "-" for p in key)


SCHEMA = """
CREATE TABLE wms_stock(item, warehouse, lot, qty, uom, as_of, base_qty, excluded);
CREATE TABLE erp_stock(item, warehouse, lot, qty, uom, as_of, base_qty, excluded);
CREATE TABLE wms_adj(adj_id, item, warehouse, lot, qty_delta, uom, reason, posted_at,
                     ref, base_delta, eff_ref, status);
CREATE TABLE erp_adj(adj_id, item, warehouse, lot, qty_delta, uom, reason, posted_at,
                     ref, base_delta, eff_ref, status);
CREATE TABLE uom_factors(item, uom, base_per_uom);
CREATE TABLE wms_key(item, warehouse, lot, qty_base, uoms);
CREATE TABLE erp_key(item, warehouse, lot, qty_base, uoms);
CREATE TABLE key_compare(item, warehouse, lot, w_qty, e_qty, w_uoms, e_uoms,
                         tol, drift, status, rules);
CREATE TABLE finding(rule, name, severity, item, warehouse, lot, status,
                     wms_qty, erp_qty, drift, explained, residual, message);
"""


def _convert(rows, factors, fires):
    """Add base_qty or base_delta. Rows with no factor are excluded."""
    for r in rows:
        value = r["qty"] if "qty" in r else r["delta"]
        if r["uom"] == "EA":
            f = Decimal(1)
        else:
            f = factors.get((r["key"][0], r["uom"]))
        r["excluded"] = f is None
        r["base"] = None if f is None else value * f
        if f is None:
            fires.add(r["key"])


def _aggregate(rows):
    agg = {}
    for r in rows:
        if r["excluded"]:
            continue
        total, uoms = agg.get(r["key"], (Decimal(0), set()))
        agg[r["key"]] = (total + r["base"], uoms | {r["uom"]})
    return agg


def _eff_ref(r):
    return r["ref"] or r["posted_at"].date().isoformat()


def reconcile(paths, out_dir, params=None):
    """Run the full comparison. Return a dict with findings, keys, and meta data.

    paths: dict with wms_stock, erp_stock, wms_adj, erp_adj, uom.
    """
    params = params or Params()
    alias = load_alias(paths["alias"]) if paths.get("alias") else None
    cost_map, currency = load_cost(paths["cost"]) if paths.get("cost") else (None, "")
    if paths.get("tol_overrides"):
        params = replace(params, tol_overrides={**params.tol_overrides,
                                                **load_tol(paths["tol_overrides"])})

    def side(s):
        return alias[s] if alias else None

    stock = {"wms": load_stock(paths["wms_stock"], "sku", side("wms")),
             "erp": load_stock(paths["erp_stock"], "item", side("erp"))}
    adj = {"wms": load_adj(paths["wms_adj"], "adj_id", "sku", "reason", side("wms")),
           "erp": load_adj(paths["erp_adj"], "txn_id", "item", "reason_code", side("erp"))}
    uom_rows = load_uom(paths["uom"])
    factors = {(i, u): f for i, u, f in uom_rows}
    item_factors = defaultdict(list)
    for i, u, f in uom_rows:
        if u != "EA" and f > 1:
            item_factors[i].append(f)

    findings = []

    def add(rule, sev, key, message, status="", w=None, e=None, d=None,
            explained=None, residual=None):
        findings.append({
            "rule": rule, "name": RULE_NAMES[rule], "severity": sev,
            "item": key[0] if key else "", "warehouse": key[1] if key else "",
            "lot": key[2] if key else "", "status": status,
            "wms_qty": exact(w), "erp_qty": exact(e), "drift": exact(d),
            "explained": exact(explained), "residual": exact(residual),
            "message": message,
        })

    # Convert to base units. Collect keys with an unknown UoM (REC010).
    bad_uom = set()
    for side in ("wms", "erp"):
        _convert(stock[side], factors, bad_uom)
    for side in ("wms", "erp"):
        _convert(adj[side], factors, set())
    agg = {s: _aggregate(stock[s]) for s in ("wms", "erp")}
    skip = {k for k in bad_uom if k not in agg["wms"] or k not in agg["erp"]}

    # Build the SQLite working database.
    os.makedirs(out_dir, exist_ok=True)
    db_path = os.path.join(out_dir, "recon.db")
    if os.path.exists(db_path):
        os.remove(db_path)
    db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)
    for s in ("wms", "erp"):
        db.executemany(
            f"INSERT INTO {s}_stock VALUES (?,?,?,?,?,?,?,?)",
            [(*r["key"], str(r["qty"]), r["uom"], r["as_of_raw"],
              exact(r["base"]), int(r["excluded"])) for r in stock[s]])
        db.executemany(
            f"INSERT INTO {s}_key VALUES (?,?,?,?,?)",
            [(*k, exact(v[0]), "|".join(sorted(v[1]))) for k, v in agg[s].items()])
    db.executemany("INSERT INTO uom_factors VALUES (?,?,?)",
                   [(i, u, str(f)) for i, u, f in uom_rows])
    # SQLite has no FULL JOIN: use a UNION of two LEFT JOINs.
    db.execute("""
        INSERT INTO key_compare(item, warehouse, lot, w_qty, e_qty, w_uoms, e_uoms)
        SELECT w.item, w.warehouse, w.lot, w.qty_base, e.qty_base, w.uoms, e.uoms
          FROM wms_key w LEFT JOIN erp_key e
            ON w.item = e.item AND w.warehouse = e.warehouse AND w.lot = e.lot
        UNION
        SELECT e.item, e.warehouse, e.lot, w.qty_base, e.qty_base, w.uoms, e.uoms
          FROM erp_key e LEFT JOIN wms_key w
            ON w.item = e.item AND w.warehouse = e.warehouse AND w.lot = e.lot
    """)
    db.executemany("DELETE FROM key_compare WHERE item=? AND warehouse=? AND lot=?",
                   list(skip))
    rows = db.execute("SELECT item, warehouse, lot, w_qty, e_qty, w_uoms, e_uoms "
                      "FROM key_compare ORDER BY item, warehouse, lot").fetchall()
    keys = {}
    for item, wh, lot, wq, eq, wu, eu in rows:
        keys[(item, wh, lot)] = {
            "key": (item, wh, lot),
            "w": Decimal(wq) if wq is not None else None,
            "e": Decimal(eq) if eq is not None else None,
            "wu": set(wu.split("|")) if wu else set(),
            "eu": set(eu.split("|")) if eu else set(),
            "rules": [], "status": "", "tol": None, "drift": None,
            "explained": None, "residual": None, "value": None,
        }

    # REC010: unknown UoM, once per key.
    for k in sorted(bad_uom):
        add("REC010", "medium", k, "UoM has no factor row; row excluded from the comparison")

    # REC001, REC002, REC009, REC004, REC005 per key.
    for k, rec in keys.items():
        w, e = rec["w"], rec["e"]
        rec["tol"] = tolerance(w, e, params, k[0])
        note = " (item tolerance)" if k[0] in params.tol_overrides else ""
        tol = rec["tol"]
        if w is not None and e is None and w != 0:
            add("REC001", "high", k, "Key is in WMS only", w=w)
            rec["rules"].append("REC001")
        if e is not None and w is None and e != 0:
            add("REC002", "high", k, "Key is in ERP only", e=e)
            rec["rules"].append("REC002")
        if (w is not None and w < 0) or (e is not None and e < 0):
            add("REC009", "medium", k, "Negative on hand", w=w, e=e,
                d=(w - e) if w is not None and e is not None else None)
            rec["rules"].append("REC009")
        if w is None or e is None:
            continue
        d = w - e
        rec["drift"] = d
        if rec["wu"] != rec["eu"]:
            add("REC004", "info", k,
                f"UoM labels differ: WMS {sorted(rec['wu'])}, ERP {sorted(rec['eu'])}",
                w=w, e=e, d=d)
            rec["rules"].append("REC004")
        rec["scale"] = False
        if abs(d) > tol and w != 0 and e != 0:
            for f in item_factors.get(k[0], []):
                if abs(w * f - e) <= tol or abs(w - e * f) <= tol:
                    rec["scale"] = True
                    add("REC005", "high", k,
                        f"Quantities match after a factor of {show(f)}{note}",
                        w=w, e=e, d=d)
                    rec["rules"].append("REC005")
                    break

    # Adjustment work: REC006 (double posts) and REC007 (unmatched).
    double = {"wms": defaultdict(Decimal), "erp": defaultdict(Decimal)}
    unmatched = {"wms": defaultdict(Decimal), "erp": defaultdict(Decimal)}
    contrib = defaultdict(lambda: {"fired": False, "pending": False})
    for s in ("wms", "erp"):
        groups = defaultdict(list)
        for r in adj[s]:
            if not r["excluded"]:
                groups[(r["key"], _eff_ref(r), r["base"])].append(r)
        for (k, ref, delta), members in sorted(groups.items(), key=lambda g: str(g[0])):
            n = len(members)
            if n < 2:
                continue
            x = (n - 1) * delta
            double[s][k] += x
            if x != 0:
                contrib[(s, k)]["fired"] = True
            add("REC006", "medium", k,
                f"{s.upper()} adjustment ref {ref} posted {n} times, "
                f"delta {show(delta)}, surplus {show(x)}")
            if k in keys:
                keys[k]["rules"].append("REC006")

    asof = {s: max((r["as_of"] for r in stock[s]), default=None) for s in stock}
    known = [v for v in asof.values() if v is not None]
    ref_time = min(known) if known else None
    grace_sec = params.grace_hours * 3600
    for s, other in (("wms", "erp"), ("erp", "wms")):
        index = defaultdict(list)
        for r in adj[other]:
            if not r["excluded"]:
                index[(r["key"], _eff_ref(r))].append(r["base"])
        for r in adj[s]:
            if r["excluded"]:
                continue
            k = r["key"]
            tol = keys[k]["tol"] if k in keys else tolerance(None, None, params, k[0])
            if any(abs(r["base"] - o) <= tol for o in index.get((k, _eff_ref(r)), [])):
                r["status"] = "MATCHED"
                continue
            unmatched[s][k] += r["base"]
            age = Decimal(int((ref_time - r["posted_at"]).total_seconds())) if ref_time else None
            if age is None or age >= grace_sec:
                r["status"] = "UNMATCHED"
                contrib[(s, k)]["fired"] = True
                add("REC007", "medium", k,
                    f"{s.upper()} adjustment {r['adj_id']} ref {_eff_ref(r)} "
                    f"delta {show(r['base'])} has no match in {other.upper()}",
                    status="UNMATCHED")
                if k in keys:
                    keys[k]["rules"].append("REC007")
            else:
                r["status"] = "PENDING"
                contrib[(s, k)]["pending"] = True

    # REC003: drift and its explanation.
    for k, rec in keys.items():
        w, e = rec["w"], rec["e"]
        if w is None or e is None:
            continue
        d, tol = rec["drift"], rec["tol"]
        if abs(d) <= tol or rec["scale"]:
            continue
        explained = (double["wms"][k] - double["erp"][k]
                     + unmatched["wms"][k] - unmatched["erp"][k])
        residual = d - explained
        fired = contrib[("wms", k)]["fired"] or contrib[("erp", k)]["fired"]
        pending = contrib[("wms", k)]["pending"] or contrib[("erp", k)]["pending"]
        if abs(residual) <= tol and fired:
            status = "EXPLAINED"
        elif abs(residual) <= tol and pending:
            status = "EXPLAINED_PENDING"
        else:
            status = "UNEXPLAINED"
        rec.update(status=status, explained=explained, residual=residual)
        add("REC003", severity(d, w, e), k,
            f"WMS {show(w)} vs ERP {show(e)}, drift {show(d)}, residual {show(residual)}"
            + (" (item tolerance)" if k[0] in params.tol_overrides else ""),
            status=status, w=w, e=e, d=d, explained=explained, residual=residual)
        rec["rules"].append("REC003")

    # REC008: file-level as-of skew.
    if asof["wms"] and asof["erp"]:
        hours = abs(Decimal(int((asof["wms"] - asof["erp"]).total_seconds()))) / 3600
        if hours > params.skew_hours:
            add("REC008", "low", None,
                f"Stock files differ by {show(hours)} h (limit {show(params.skew_hours)} h)")

    active = list(RULE_NAMES)[:10]

    # REC011: alias applied, once per canonical key.
    if alias:
        active.append("REC011")
        applied = defaultdict(list)
        for s in ("wms", "erp"):
            for r in stock[s] + adj[s]:
                text = f"alias {r['alias_from']} applied on {s.upper()}"
                if r["alias_from"] and text not in applied[r["key"]]:
                    applied[r["key"]].append(text)
        for k in sorted(applied):
            add("REC011", "info", k, "; ".join(applied[k]))

    # REC013: lot drifts that cancel inside one item and warehouse.
    if params.lot_rollup:
        active.append("REC013")
        groups = defaultdict(list)
        for k, rec in keys.items():
            groups[(k[0], k[1])].append(rec)
        zero = Decimal(0)
        for (item, wh), recs in sorted(groups.items()):
            hits = [(r["key"][2], (r["w"] or zero) - (r["e"] or zero))
                    for r in recs
                    if "REC001" in r["rules"] or "REC002" in r["rules"]
                    or r["status"] == "UNEXPLAINED"]
            net = sum(((r["w"] or zero) - (r["e"] or zero) for r in recs), zero)
            sum_w = sum((r["w"] or zero for r in recs), zero)
            sum_e = sum((r["e"] or zero for r in recs), zero)
            if (any(d > 0 for _, d in hits) and any(d < 0 for _, d in hits)
                    and abs(net) <= tolerance(sum_w, sum_e, params, item)):
                lots = ", ".join(f"{lot or '-'} {'+' if d > 0 else ''}{show(d)}"
                                 for lot, d in hits)
                add("REC013", "medium", (item, wh, ""),
                    f"Lot drifts net to {show(net)} in the group: {lots}",
                    status="RELOT_SUSPECTED")

    # Cost and value of drift (REC012).
    cost = None
    if cost_map is not None:
        active.append("REC012")
        missing = set()
        values = []
        for f in findings:
            if f["rule"] not in VALUE_RULES:
                continue
            unit = cost_map.get(f["item"])
            if unit is None:
                missing.add(f["item"])
                f["unit_cost"] = f["value"] = ""
                continue
            qty = {"REC001": f["wms_qty"], "REC002": f["erp_qty"]}.get(f["rule"], f["drift"])
            value = abs(Decimal(qty)) * unit
            f["unit_cost"], f["value"] = exact(unit), exact(value)
            values.append(value)
            if f["rule"] == "REC003":
                keys[(f["item"], f["warehouse"], f["lot"])]["value"] = value
        for item in sorted(missing):
            add("REC012", "low", (item, "", ""),
                "No cost row for this item; value left out of the totals")
        for f in findings:
            f.setdefault("unit_cost", "")
            f.setdefault("value", "")
        part = {"EXPLAINED": Decimal(0), "EXPLAINED_PENDING": Decimal(0),
                "UNEXPLAINED": Decimal(0)}
        for f in findings:
            if f["rule"] == "REC003" and f["value"]:
                part[f["status"]] += Decimal(f["value"])
        cost = {"currency": currency, "total": sum(values, Decimal(0)),
                "explained": part["EXPLAINED"], "pending": part["EXPLAINED_PENDING"],
                "unexplained": part["UNEXPLAINED"]}

    # Save results back to SQLite.
    for s in ("wms", "erp"):
        db.executemany(
            f"INSERT INTO {s}_adj VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(r["adj_id"], *r["key"], str(r["delta"]), r["uom"], r["reason"],
              r["posted_raw"], r["ref"], exact(r["base"]), _eff_ref(r),
              "EXCLUDED_UOM" if r["excluded"] else r["status"]) for r in adj[s]])
    order = list(RULE_NAMES)
    findings.sort(key=lambda f: (order.index(f["rule"]), f["item"], f["warehouse"], f["lot"],
                                 f["message"]))
    cols = BASE_FIELDS + (["unit_cost", "value"] if cost else [])
    if cost:
        db.execute("ALTER TABLE finding ADD COLUMN unit_cost")
        db.execute("ALTER TABLE finding ADD COLUMN value")
    db.executemany(
        f"INSERT INTO finding VALUES ({','.join('?' * len(cols))})",
        [tuple(f[c] for c in cols) for f in findings])
    db.executemany(
        "UPDATE key_compare SET tol=?, drift=?, status=?, rules=? "
        "WHERE item=? AND warehouse=? AND lot=?",
        [(exact(r["tol"]), exact(r["drift"]), r["status"], ",".join(r["rules"]), *k)
         for k, r in keys.items()])
    db.commit()
    db.close()

    counts = defaultdict(int)
    statuses = defaultdict(int)
    for f in findings:
        counts[f["rule"]] += 1
        if f["rule"] == "REC003":
            statuses[f["status"]] += 1
    wf = {"EXPLAINED": Decimal(0), "EXPLAINED_PENDING": Decimal(0), "UNEXPLAINED": Decimal(0)}
    for r in keys.values():
        if r["status"]:
            wf[r["status"]] += abs(r["drift"])
    blocking = (statuses["UNEXPLAINED"] or counts["REC001"] or counts["REC002"]
                or any(f["severity"] in BLOCKING for f in findings))
    return {
        "findings": findings, "keys": list(keys.values()),
        "counts": dict(counts), "statuses": dict(statuses),
        "waterfall": wf, "exit_code": 1 if blocking else 0,
        "asof": asof, "params": params, "db_path": db_path,
        "warehouses": sorted({k[1] for k in keys}),
        "active_rules": active, "cost": cost,
    }
