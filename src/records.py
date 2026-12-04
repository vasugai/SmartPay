"""Load normalized invoice, purchase order and receipt lines."""

import csv
import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path


DATA_DIR = Path("data/acmemini_synthetic")


def identifier(value):
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,39}", value):
        raise ValueError(f"Invalid identifier: {value!r}")
    return value


def quantity(value, minimum=1):
    result = int(value)
    if not minimum <= result <= 1_000_000:
        raise ValueError(f"Quantity out of range: {value!r}")
    return result


def currency_code(value):
    if not re.fullmatch(r"[A-Z]{3}", value):
        raise ValueError(f"Invalid currency code: {value!r}")
    return value


def money(value):
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", value):
        raise ValueError(f"Invalid amount: {value!r}")
    result = Decimal(value)
    if not 0 < result <= 100_000_000_000:
        raise ValueError(f"Amount out of range: {value!r}")
    return result


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    entity: str
    vendor_id: str
    po_id: str
    line: int
    sku: str
    currency: str
    qty: int
    amount: Decimal
    channel: str
    market: str

    @classmethod
    def from_row(cls, row):
        return cls(
            identifier(row["invoice_id"]), identifier(row["entity"]),
            identifier(row["vendor_id"]), identifier(row["po_id"]),
            quantity(row["line"]), identifier(row["sku"]), currency_code(row["currency"]),
            quantity(row["qty"]), money(row["amount"]), identifier(row["channel"].upper()).lower(),
            identifier(row["market"]),
        )

    @property
    def po_key(self):
        return self.entity, self.po_id, self.line


@dataclass(frozen=True)
class PurchaseOrder:
    vendor_id: str
    sku: str
    currency: str
    qty: int
    unit_price: Decimal
    erp: str


@dataclass
class Dataset:
    invoices: dict[str, Invoice] = field(default_factory=dict)
    orders: dict[tuple, PurchaseOrder] = field(default_factory=dict)
    receipts: dict[tuple, int] = field(default_factory=lambda: defaultdict(int))
    labels: dict[str, int] = field(default_factory=dict)
    fingerprint: str = ""


def csv_rows(directory, name):
    with (directory / f"{name}.csv").open(newline="", encoding="utf-8") as file:
        yield from csv.DictReader(file)


def po_key(row):
    return identifier(row["entity"]), identifier(row["po_id"]), quantity(row["line"])


def add_unique(records, key, value):
    if key in records:
        raise ValueError(f"Duplicate record: {key}")
    records[key] = value


def load_dataset(directory: Path):
    data = Dataset()
    for row in csv_rows(directory, "invoices"):
        invoice = Invoice.from_row(row)
        add_unique(data.invoices, invoice.invoice_id, invoice)

    for row in csv_rows(directory, "purchase_orders"):
        order = PurchaseOrder(
            identifier(row["vendor_id"]), identifier(row["sku"]), currency_code(row["currency"]),
            quantity(row["qty"]), money(row["unit_price"]), row["erp"],
        )
        add_unique(data.orders, po_key(row), order)

    seen_receipts = set()
    for row in csv_rows(directory, "receipts"):
        key = po_key(row)
        receipt = (*key, identifier(row["receipt_id"]))
        if receipt in seen_receipts or key not in data.orders:
            raise ValueError(f"Duplicate receipt or unknown PO line: {receipt}")
        seen_receipts.add(receipt)
        data.receipts[key] += quantity(row["accepted_qty"], minimum=0)

    for row in csv_rows(directory, "labels"):
        if row["mismatch"] not in {"0", "1"}:
            raise ValueError("Labels must use 0 (clear) or 1 (mismatch).")
        add_unique(data.labels, row["invoice_id"], int(row["mismatch"]))
    if data.invoices.keys() != data.labels.keys():
        raise ValueError("Each invoice must have exactly one label.")

    digest = hashlib.sha256()
    for name in ("invoices", "purchase_orders", "receipts", "labels"):
        digest.update((directory / f"{name}.csv").read_bytes())
    data.fingerprint = digest.hexdigest()
    return data
