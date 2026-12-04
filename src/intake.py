"""Read the demo's single-line PDF, e-mail and EDIFACT documents."""

import argparse
import json
from dataclasses import asdict
from email import policy
from email.parser import BytesParser
from pathlib import Path

from pypdf import PdfReader

from src.records import Invoice, currency_code, identifier, money, quantity


def unique_field(fields, key, value):
    if key in fields:
        raise ValueError(f"Repeated field: {key}")
    fields[key] = value


def labeled_text(text):
    fields = {}
    allowed = {
        "document", "invoice_id", "entity", "vendor_id", "po_id", "line",
        "sku", "currency", "qty", "amount", "unit_price", "erp", "market",
    }
    for line in text.splitlines():
        label, _, value = line.partition(":")
        key = label.strip().lower().replace(" ", "_")
        if key in allowed:
            unique_field(fields, key, value.strip())
    return fields


def edi_fields(text):
    """Read the partner profile documented in data/README.md."""
    fields = {}
    references = {"IA": "entity", "ON": "po_id", "ZZZ": "market", "ER": "erp"}
    for segment in text.split("'"):
        tag, *values = segment.strip().split("+")
        if tag == "BGM" and len(values) >= 2:
            if values[0] not in {"380", "220"}:
                raise ValueError("EDI document must be an invoice (380) or order (220).")
            is_invoice = values[0] == "380"
            unique_field(fields, "document", "invoice" if is_invoice else "purchase_order")
            unique_field(fields, "invoice_id" if is_invoice else "po_id", values[1])
        elif tag == "RFF" and values:
            qualifier, _, value = values[0].partition(":")
            if qualifier in references:
                unique_field(fields, references[qualifier], value)
        elif tag == "NAD" and len(values) >= 2 and values[0] == "SU":
            unique_field(fields, "vendor_id", values[1].split(":")[0])
        elif tag == "CUX" and values:
            qualifier, _, value = values[0].partition(":")
            if qualifier == "2":
                unique_field(fields, "currency", value.split(":")[0])
        elif tag == "LIN" and len(values) >= 3:
            unique_field(fields, "line", values[0])
            unique_field(fields, "sku", values[2].split(":")[0])
        elif tag in {"QTY", "MOA", "PRI"} and values:
            qualifier, _, value = values[0].partition(":")
            key = {("QTY", "47"): "qty", ("QTY", "21"): "qty",
                   ("MOA", "203"): "amount", ("PRI", "AAA"): "unit_price"}.get((tag, qualifier))
            if key:
                unique_field(fields, key, value.split(":")[0])
    return fields


def extract(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(path)
        fields = labeled_text("\n".join(page.extract_text() or "" for page in reader.pages))
        channel = "pdf"
    elif suffix == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        body = message.get_body(preferencelist=("plain",))
        if body is None:
            raise ValueError("The e-mail needs a plain-text body for this demo.")
        fields = labeled_text(body.get_content())
        channel = "email"
    elif suffix == ".edi":
        fields = edi_fields(path.read_text(encoding="utf-8"))
        channel = "edi"
    else:
        raise ValueError("Use a .pdf, .eml or .edi file.")

    kind = fields.get("document", "").lower().replace(" ", "_")
    try:
        if kind == "invoice":
            values = asdict(Invoice.from_row({**fields, "channel": channel}))
            values["amount"] = str(values["amount"])
        elif kind == "purchase_order":
            values = {key: identifier(fields[key]) for key in ("entity", "vendor_id", "po_id", "sku", "erp")}
            values.update(
                line=quantity(fields["line"]), qty=quantity(fields["qty"]),
                currency=currency_code(fields["currency"]),
                unit_price=str(money(fields["unit_price"])), channel=channel,
            )
        else:
            raise ValueError("No supported document type found. Image-only PDFs need OCR.")
    except KeyError as error:
        raise ValueError(f"Missing required field: {error.args[0]}") from error
    return {"document": kind, **values}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(extract(args.file), indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
