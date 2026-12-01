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


def load_stock(path, item_col):
    cols = [item_col, "warehouse", "lot", "qty", "uom", "as_of"]
    out = []
    for n, r in read_rows(path, cols):
        where = f"{path} line {n}"
        out.append({
            "key": norm_key(r[item_col], r["warehouse"], r["lot"]),
            "qty": to_dec(r["qty"], where),
            "uom": r["uom"].strip().upper(),
            "as_of": to_time(r["as_of"], where),
            "as_of_raw": r["as_of"].strip(),
        })
    return out


def load_adj(path, id_col, item_col, reason_col):
    cols = [id_col, item_col, "warehouse", "lot", "qty_delta", "uom",
            reason_col, "posted_at", "ref"]
    out = []
    for n, r in read_rows(path, cols):
        where = f"{path} line {n}"
        out.append({
            "adj_id": r[id_col].strip(),
            "key": norm_key(r[item_col], r["warehouse"], r["lot"]),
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
