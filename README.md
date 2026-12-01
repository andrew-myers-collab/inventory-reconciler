# inventory-reconciler

[![ci](https://github.com/andrew-myers-collab/inventory-reconciler/actions/workflows/ci.yml/badge.svg)](https://github.com/andrew-myers-collab/inventory-reconciler/actions/workflows/ci.yml)

Warehouse and ERP stock files drift apart because of timing, double-posted adjustments, and unit-of-measure (UoM) errors. This tool loads both exports into SQLite, compares them per item, warehouse, and lot, and explains each difference with a fixed rule order. It reads files only. It never writes to any system.

## Quick start

Python 3.12 or newer. No dependencies.

```
python -m inventory_reconciler demo
python -m inventory_reconciler generate-sample --out data
python -m unittest discover -s tests -t .
```

`demo` writes everything to `./demo_out`. It exits with code 1 because the sample data contains planted problems.

To reconcile your own files:

```
python -m inventory_reconciler reconcile --wms-stock wms_stock.csv --erp-stock erp_stock.csv \
  --wms-adj wms_adj.csv --erp-adj erp_adj.csv --uom uom_factors.csv --out out \
  [--pct-tol 0.005] [--abs-tol 1] [--skew-hours 6] [--grace-hours 24] [--format md|csv|json|all]
```

Output in `--out`: `recon.db`, `report.md`, `findings.csv`, `findings.json`. Exit codes: 0 = clean, 1 = at least one UNEXPLAINED drift, REC001, REC002, or a high or medium finding, 2 = input error (message on stderr as `error: <text>`).

## Sample output

Real output of `python -m inventory_reconciler demo`:

```
Warehouses: W1, W2
as_of WMS 2026-03-02T06:00:00Z, ERP 2026-03-02T15:00:00Z
Tolerance: pct 0.005, abs 1, skew 6 h, grace 24 h

Rule    Name                         Count
REC001  WMS only                         6
REC002  ERP only                         4
REC003  Drift                           19
REC004  UoM label differs                5
REC005  Suspected UoM scale              4
REC006  Double-posted adjustment         5
REC007  Unmatched adjustment             4
REC008  As-of skew                       1
REC009  Negative on hand                 2
REC010  Unknown UoM                      3

total |drift| 210, explained 101, pending 12, unexplained 97

Top 5 UNEXPLAINED keys:
  DEMO-1015/W1/L01: WMS 100, ERP 80, drift 20
  DEMO-1029/W2/L01: WMS 100, ERP 80, drift 20
  DEMO-1027/W2/L02: WMS 400, ERP 388, drift 12
  DEMO-1042/W2/L01: WMS 400, ERP 388, drift 12
  DEMO-1048/W2/L02: WMS 400, ERP 388, drift 12

Files written:
  demo_out\recon.db
  demo_out\findings.csv
  demo_out\findings.json
  demo_out\report.md

exit code 1
```

## Input files

UTF-8 CSV with a header. Timestamps are ISO 8601 UTC.

| File | Columns |
|---|---|
| wms_stock.csv | sku, warehouse, lot, qty, uom, as_of |
| erp_stock.csv | item, warehouse, lot, qty, uom, as_of |
| wms_adj.csv | adj_id, sku, warehouse, lot, qty_delta, uom, reason, posted_at, ref |
| erp_adj.csv | txn_id, item, warehouse, lot, qty_delta, uom, reason_code, posted_at, ref |
| uom_factors.csv | item, uom, base_per_uom |

The key is item, warehouse, and lot. Item and warehouse are trimmed and upper-cased. Lot is trimmed. A blank lot is a valid key. Rows with the same key in one stock file are summed after conversion.

## Rules

The tool runs the rules in this order: REC010, REC001, REC002, REC009, REC004, REC005, REC006, REC007, REC003, REC008.

| Rule | Name | Severity | Fires when |
|---|---|---|---|
| REC001 | WMS only | high | Key is in WMS, not in ERP, and the quantity is not zero |
| REC002 | ERP only | high | Mirror of REC001 |
| REC003 | Drift | by size | Key is in both, abs(w - e) is above tolerance, and REC005 did not fire. Status: EXPLAINED, EXPLAINED_PENDING, or UNEXPLAINED |
| REC004 | UoM label differs | info | Key is in both and the set of UoM labels differs, even when quantities match |
| REC005 | Suspected UoM scale | high | One side times a factor above 1 for that item equals the other side, inside tolerance. Replaces REC003 for the key |
| REC006 | Double-posted adjustment | medium | One file has the same key, ref, and base delta two or more times |
| REC007 | Unmatched adjustment | medium | An adjustment has no match in the other system and is older than the grace window. A newer one is PENDING and fires no finding |
| REC008 | As-of skew | low | The latest as_of of the two stock files differs by more than `--skew-hours` |
| REC009 | Negative on hand | medium | Either system shows a negative quantity |
| REC010 | Unknown UoM | medium | A stock row has a UoM other than EA and no factor row. The row is excluded |

REC003 explanation: `explained = (WMS double-post surplus - ERP double-post surplus) + unmatched WMS deltas - unmatched ERP deltas`. `residual = drift - explained`. The status is EXPLAINED when the residual is inside tolerance and an adjustment contributed. It is EXPLAINED_PENDING when only PENDING adjustments contributed. Otherwise it is UNEXPLAINED. The waterfall in the report splits total absolute drift of REC003 keys by status. REC005 keys are not in it.

## Tolerance and UoM notes

- Tolerance in base units: `max(abs_tol, ceil(pct_tol * max(abs(w), abs(e))))`. Quantity 1000 gives 5. Quantity 10 gives 1. A drift equal to tolerance does not fire.
- Severity of a drift: share = abs(d) / max(abs(w), abs(e)). High at 5% or more, medium at 1% or more, else low.
- The base unit is EA with factor 1. Any other UoM needs a row in `uom_factors.csv`. The tool never guesses a factor.
- A key with an excluded (unknown UoM) row is not compared when either side has no rows left.
- An adjustment is matched when the other system has the same key and ref, and a delta within tolerance. A blank ref becomes the posted date.
- Adjustments with an unknown UoM are excluded and marked `EXCLUDED_UOM` in the database. They raise no REC010.
- Displayed numbers round half up to 3 decimals. Stored values are exact.

## Design notes

- Decimal, not float: stock files hold decimal quantities, and binary rounding would create false drift near the tolerance edge. The code uses `decimal.Decimal` for all quantity math.
- SQLite: the analyst can open `recon.db` and query `key_compare`, `finding`, and the adjustment tables with plain SQL. SQLite has no FULL JOIN, so `key_compare` is a UNION of two LEFT JOINs. Totals are summed in Python because SQLite SUM uses binary floating point.
- Rule order: structural rules run first (missing keys, UoM). Adjustment rules run before drift, because REC003 needs their results to explain the drift. REC005 runs before REC003 so a scale error is not reported as plain drift.

## Limits

- No fuzzy item matching. Keys must match after trim and upper-case.
- No lot genealogy, cost, valuation, or currency.
- Stock `as_of` is one value per file (the latest row). Rows in the same file do not need the same value.
- The grace window uses the earlier of the two file `as_of` values.
- The tool checks stock files. It makes no claim of compliance with any rule or standard.
- Unit tests cover the rules on small fixtures and the planted sample. The tool has not been run on real exports.

All data is synthetic.
