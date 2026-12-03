"""Read and validate the CSV input files."""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


class InputError(Exception):
    """Raised for a missing file, a missing column, or a bad value."""


def norm_key(item, warehouse, lot):
    return (item.strip().upper(), warehouse.strip().upper(), lot.strip())


def to_dec(text, where):
    try:
        value = Decimal((text or "").strip())
    except InvalidOperation:
        raise InputError(f"{where}: bad number '{text}'")
    if not value.is_finite():
        raise InputError(f"{where}: bad number '{text}'")
    return value


def to_time(text, where):
    try:
        value = datetime.fromisoformat((text or "").strip().replace("Z", "+00:00"))
    except ValueError:
        raise InputError(f"{where}: bad timestamp '{text}'")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def read_rows(path, columns):
    """Return a list of (line number, row dict). Check that all columns exist."""
    try:
        handle = open(path, encoding="utf-8-sig", newline="")
    except OSError:
        raise InputError(f"cannot read file {path}")
    with handle:
        reader = csv.DictReader(handle)
        header = [h.strip() for h in (reader.fieldnames or [])]
        for col in columns:
            if col not in header:
                raise InputError(f"{path}: missing column '{col}'")
        reader.fieldnames = header
        return [(n, row) for n, row in enumerate(reader, start=2)]


def apply_alias(item, alias):
    """Return (item, alias used or None). One level only."""
    code = item.strip().upper()
    if alias and code in alias and alias[code] != code:
        return alias[code], code
    return code, None


def load_stock(path, item_col, alias=None):
    cols = [item_col, "warehouse", "lot", "qty", "uom", "as_of"]
    out = []
    for n, r in read_rows(path, cols):
        where = f"{path} line {n}"
        item, used = apply_alias(r[item_col], alias)
        out.append({
            "alias_from": used,
            "key": norm_key(item, r["warehouse"], r["lot"]),
            "qty": to_dec(r["qty"], where),
            "uom": r["uom"].strip().upper(),
            "as_of": to_time(r["as_of"], where),
            "as_of_raw": r["as_of"].strip(),
        })
    return out


def load_adj(path, id_col, item_col, reason_col, alias=None):
    cols = [id_col, item_col, "warehouse", "lot", "qty_delta", "uom",
            reason_col, "posted_at", "ref"]
    out = []
    for n, r in read_rows(path, cols):
        where = f"{path} line {n}"
        item, used = apply_alias(r[item_col], alias)
        out.append({
            "adj_id": r[id_col].strip(),
            "alias_from": used,
            "key": norm_key(item, r["warehouse"], r["lot"]),
            "delta": to_dec(r["qty_delta"], where),
            "uom": r["uom"].strip().upper(),
            "reason": r[reason_col].strip(),
            "posted_at": to_time(r["posted_at"], where),
            "posted_raw": r["posted_at"].strip(),
            "ref": (r["ref"] or "").strip(),
        })
    return out


def load_uom(path):
    out = []
    for n, r in read_rows(path, ["item", "uom", "base_per_uom"]):
        where = f"{path} line {n}"
        factor = to_dec(r["base_per_uom"], where)
        if factor <= 0:
            raise InputError(f"{where}: factor must be above zero")
        out.append((r["item"].strip().upper(), r["uom"].strip().upper(), factor))
    return out


def load_alias(path):
    """Return {"wms": {alias: item}, "erp": {alias: item}}. Check for chains and clashes."""
    side = {"wms": {}, "erp": {}}
    pairs = []
    for n, r in read_rows(path, ["alias", "item", "source"]):
        where = f"{path} line {n}"
        alias = r["alias"].strip().upper()
        item = r["item"].strip().upper()
        if not alias or not item:
            raise InputError(f"{where}: alias and item must not be blank")
        source = (r["source"] or "").strip().lower() or "both"
        if source not in ("wms", "erp", "both"):
            raise InputError(f"{where}: source must be wms, erp, or both")
        pairs.append((alias, item))
        for s in ("wms", "erp") if source == "both" else (source,):
            if side[s].get(alias, item) != item:
                raise InputError(f"{where}: alias '{alias}' maps to two items for {s}")
            side[s][alias] = item
    items = {i for _, i in pairs}
    for alias, _ in pairs:
        if alias in items:
            raise InputError(f"{path}: alias '{alias}' is also an item (chain)")
    return side


def load_cost(path):
    """Return ({item: unit cost}, currency or "")."""
    cost, currencies = {}, set()
    with open(path, encoding="utf-8-sig", newline="") as handle:
        has_currency = "currency" in [h.strip() for h in (csv.DictReader(handle).fieldnames or [])]
    for n, r in read_rows(path, ["item", "unit_cost_base"]):
        where = f"{path} line {n}"
        item = r["item"].strip().upper()
        value = to_dec(r["unit_cost_base"], where)
        if value < 0:
            raise InputError(f"{where}: cost must be 0 or more")
        if item in cost and cost[item] != value:
            raise InputError(f"{where}: item '{item}' has two costs")
        cost[item] = value
        if has_currency:
            currencies.add((r.get("currency") or "").strip().upper())
    if len(currencies) > 1:
        raise InputError(f"{path}: currency differs between rows")
    return cost, (currencies.pop() if currencies else "")


def load_tol(path):
    """Return {item: (pct or None, abs or None)}. Blank cells keep the global value."""
    out = {}
    for n, r in read_rows(path, ["item", "pct_tol", "abs_tol"]):
        where = f"{path} line {n}"
        item = r["item"].strip().upper()
        if not item:
            raise InputError(f"{where}: item must not be blank")
        vals = []
        for col in ("pct_tol", "abs_tol"):
            text = (r[col] or "").strip()
            v = to_dec(text, where) if text else None
            if v is not None and v < 0:
                raise InputError(f"{where}: {col} must be 0 or more")
            vals.append(v)
        if item in out and out[item] != tuple(vals):
            raise InputError(f"{where}: item '{item}' appears twice")
        if any(v is not None for v in vals):
            out[item] = tuple(vals)
    return out
