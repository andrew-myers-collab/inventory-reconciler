# inventory-reconciler

[![ci](https://github.com/andrew-myers-collab/inventory-reconciler/actions/workflows/ci.yml/badge.svg)](https://github.com/andrew-myers-collab/inventory-reconciler/actions/workflows/ci.yml)

Warehouse and ERP stock files drift apart because of timing, double-posted adjustments, and unit-of-measure (UoM) errors. This tool loads both exports into SQLite, compares them per item, warehouse, and lot, and explains each difference with a fixed rule order. It reads files only. It never writes to any system.

## Quick start

Python 3.12 or newer. No dependencies.

```
python -m inventory_reconciler demo
python -m inventory_reconciler demo --extended
python -m inventory_reconciler generate-sample --out data [--extended]
python -m unittest discover -s tests -t .
```

`demo` writes everything to `./demo_out`. It exits with code 1 because the sample data contains planted problems. `demo --extended` also turns on the four options in the section "Optional features" and prints the extra lines. It exits with code 1 as well.

To reconcile your own files:

```
python -m inventory_reconciler reconcile --wms-stock wms_stock.csv --erp-stock erp_stock.csv \
  --wms-adj wms_adj.csv --erp-adj erp_adj.csv --uom uom_factors.csv --out out \
  [--pct-tol 0.005] [--abs-tol 1] [--skew-hours 6] [--grace-hours 24] [--format md|csv|json|all]   [--alias alias.csv] [--cost cost.csv] [--tol-file tol_overrides.csv] [--lot-rollup]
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

Output of `python -m inventory_reconciler demo --extended` (new lines only; the sample files then hold extra rows with their own planted keys, listed under `extended` in `planted.json`):

```
REC011  Item alias applied               2
REC012  No cost row                      1
REC013  Re-lot suspected                 2

Value: total 2539.63, explained 99.25, pending 20.50, unexplained 135.63 USD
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

Optional files: `alias.csv` (alias, item, source), `cost.csv` (item, unit_cost_base, currency), and `tol_overrides.csv` (item, pct_tol, abs_tol). See "Optional features".

The key is item, warehouse, and lot. Item and warehouse are trimmed and upper-cased. Lot is trimmed. A blank lot is a valid key. Rows with the same key in one stock file are summed after conversion.

## Rules

The tool runs the rules in this order: REC010, REC001, REC002, REC009, REC004, REC005, REC006, REC007, REC003, REC008, then REC011, REC013, and REC012 when their option is on. REC011 to REC013 appear in the rule table only when their option is on.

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
| REC011 | Item alias applied | info | `--alias` only. An alias changed the item code of a stock or adjustment row. One finding per canonical key, for example `alias DEMO-1001-OLD applied on WMS` |
| REC012 | No cost row | low | `--cost` only. An item has a REC001, REC002, REC003, or REC005 finding and no cost row. One per item. Its value stays blank and is left out of the totals |
| REC013 | Re-lot suspected | medium | `--lot-rollup` only. See "Optional features". Status RELOT_SUSPECTED |

REC003 explanation: `explained = (WMS double-post surplus - ERP double-post surplus) + unmatched WMS deltas - unmatched ERP deltas`. `residual = drift - explained`. The status is EXPLAINED when the residual is inside tolerance and an adjustment contributed. It is EXPLAINED_PENDING when only PENDING adjustments contributed. Otherwise it is UNEXPLAINED. The waterfall in the report splits total absolute drift of REC003 keys by status. REC005 keys are not in it.

## Optional features

With no option, the output is the same as before: same columns, same report, same rule table, same exit codes. New columns, lines, and rules appear only when you use an option. Quantity and money math use `decimal.Decimal`. Money shows with 2 decimals, half up. Stored values stay exact.

### Item alias table: `--alias alias.csv`

Columns: `alias,item,source`. `source` is `wms`, `erp`, or `both`. A blank source means `both`. Before the key is built, the trimmed and upper-cased item code is replaced by `item` when it matches an alias for that side. The tool applies this to stock rows and adjustment rows. It matches only the pairs in the file. There is no fuzzy logic, and only one level. Rows that share a key after the alias are summed. REC011 (info) fires once per canonical key. These cases exit with code 2: an alias that is also the `item` of a row (a chain), the same alias and side with two different items, a blank `alias` or `item`, and a bad `source`.

### Cost and value of drift: `--cost cost.csv`

Columns: `item,unit_cost_base,currency`. The `currency` column is optional. When present, it must be the same on all rows. `unit_cost_base` is 0 or more per base unit (EA). A negative cost, a bad number, or a mixed currency exits with code 2. Value is `abs(drift) * unit_cost_base` for REC003 and REC005, and `abs(qty) * unit_cost_base` for REC001 and REC002. Example: drift 20 at cost 2.5 gives 50.00. Drift 12 at cost 0.125 gives 1.50. `findings.csv` and `findings.json` get the columns `unit_cost` and `value`. The summary and `report.md` get a `Value:` line. Its total covers REC001, REC002, REC003, and REC005. The explained, pending, and unexplained parts cover REC003 only. The top 5 UNEXPLAINED list sorts by value, then by key. The database `finding` table gets the same two columns with exact values.

### Re-lot detection: `--lot-rollup`

The tool groups keys by item and warehouse. It takes the keys with REC001, REC002, or an UNEXPLAINED REC003. It sums `w - e` over all keys of the group (a missing side counts as 0). REC013 (medium) fires once per group when at least two of those keys have drifts of opposite sign and `abs(sum)` is inside tolerance. Tolerance is the normal tolerance on the group totals. Example: item X in W1, WMS L01 100 and L02 20, ERP L01 60 and L02 60. The drifts are +40 and -40, the sum is 0, tolerance is 1, and REC013 fires. The lot-level findings stay. REC013 is medium, so it counts for exit code 1.

### Per-item tolerance: `--tol-file tol_overrides.csv`

Columns: `item,pct_tol,abs_tol`. A blank cell keeps the global value. For a listed item the tolerance is `max(abs_tol_i, ceil(pct_tol_i * max(abs(w), abs(e))))`. The adjustment match uses the same value. The REC003 and REC005 messages of that item end with `(item tolerance)`. A bad or negative number exits with code 2. In code, `tolerance(w, e, params, item=None)` keeps its 3-argument form.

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

- No fuzzy item matching. Keys must match after trim and upper-case, or through a pair in the alias file (one level, no chains).
- No lot genealogy. `--lot-rollup` only flags lot drifts that cancel inside one item and warehouse. It does not trace lots.
- Cost is one unit cost per item in one currency. There is no currency conversion, no cost by warehouse, and no cost by lot. Values are not accounting values.
- Stock `as_of` is one value per file (the latest row). Rows in the same file do not need the same value.
- The grace window uses the earlier of the two file `as_of` values.
- The tool checks stock files. It makes no claim of compliance with any rule or standard.
- Unit tests cover the rules on small fixtures and the planted sample. The tool has still not run on real exports.

All data is synthetic.

## License

MIT. See [LICENSE](LICENSE).
