"""Generate the bundled synthetic AcmeMini substitute."""

import argparse
import csv
import random
from decimal import Decimal
from pathlib import Path


COLUMNS = {
    "invoices": "invoice_id entity vendor_id po_id line sku currency qty amount channel market",
    "purchase_orders": "entity po_id line vendor_id sku currency qty unit_price erp",
    "receipts": "entity po_id line receipt_id accepted_qty",
    "labels": "invoice_id mismatch case",
}


def generate(directory: Path):
    rng = random.Random(72)
    tables = {name: [] for name in COLUMNS}
    markets = [
        ("DE", "EUR", "SAP"),
        ("FR", "EUR", "SAP"),
        ("US", "USD", "Oracle"),
        ("GB", "GBP", "Oracle"),
        ("IN", "INR", "SAP"),
    ]
    cases = [
        "clean", "partial_invoice", "rounding", "approved_variance",
        "overcharge", "small_overcharge", "short_receipt", "one_short",
        "over_order", "missing_receipt", "missing_po", "wrong_vendor",
        "wrong_currency", "wrong_sku", "prior_duplicate",
    ]
    weights = [47, 12, 10, 5, 4, 4, 4, 3, 2, 2, 2, 1, 1, 1, 2]

    for vendor in range(1, 121):
        market, currency, erp = markets[(vendor - 1) % len(markets)]
        entity = f"ACME-{market}"
        vendor_id = f"V-{vendor:03d}"

        for index in range(1, 11):
            serial = (vendor - 1) * 10 + index
            invoice_id, po_id = f"INV-{serial:04d}", f"PO-{serial:04d}"
            sku = f"PART-{rng.randint(1, 30):02d}"
            ordered = rng.randint(10, 300)
            price = Decimal(rng.randint(350, 8250)) / 100
            channel = rng.choice(("pdf", "email", "edi"))
            case = rng.choices(cases, weights=weights, k=1)[0]

            # Reserve three identifiable cases for the walkthrough.
            case = {1: "overcharge", 2: "clean", 3: "short_receipt"}.get(serial, case)
            channel = {1: "pdf", 2: "email", 3: "edi"}.get(serial, channel)
            invoice_qty = ordered
            received = ordered
            if case == "partial_invoice":
                invoice_qty = received = ordered // 2
            elif case == "short_receipt":
                received = ordered * 3 // 4
            elif case == "one_short":
                received = ordered - 1
            elif case == "over_order":
                invoice_qty = ordered + rng.randint(1, 8)
            elif case == "missing_receipt":
                received = 0

            amount = price * invoice_qty
            if case == "rounding":
                amount += Decimal("0.03")
            elif case in {"approved_variance", "small_overcharge"}:
                # The visible fields cannot tell whether a small change was authorized.
                amount *= Decimal(rng.choice(("1.006", "1.012", "1.018", "1.025")))
            elif case == "overcharge":
                amount *= Decimal(rng.choice(("1.08", "1.12", "1.18")))

            invoice_vendor = vendor_id
            if case == "wrong_vendor":
                invoice_vendor = f"V-{vendor % 120 + 1:03d}"

            invoice_currency = currency
            if case == "wrong_currency":
                invoice_currency = "USD" if currency == "EUR" else "EUR"

            invoice_sku = "PART-99" if case == "wrong_sku" else sku
            tables["invoices"].append((
                invoice_id, entity, invoice_vendor, po_id, 1, invoice_sku,
                invoice_currency, invoice_qty, f"{amount:.2f}", channel, market,
            ))
            if case != "missing_po":
                tables["purchase_orders"].append((
                    entity, po_id, 1, vendor_id, sku, currency, ordered, f"{price:.2f}", erp,
                ))
                if received:
                    first = received // 2
                    tables["receipts"].append((entity, po_id, 1, f"GR-{serial:04d}-A", first))
                    tables["receipts"].append((entity, po_id, 1, f"GR-{serial:04d}-B", received - first))

            mismatch = case not in {"clean", "partial_invoice", "rounding", "approved_variance"}
            tables["labels"].append((invoice_id, int(mismatch), case))

    directory.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        with (directory / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(COLUMNS[name].split())
            writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("data/acmemini_synthetic"))
    generate(parser.parse_args().directory)
