# AcmeMini substitute

`acmemini_synthetic/` contains generated data and `samples/` contains six example documents. The case study's original AcmeMini files were unavailable. This substitute uses seed 72 and can be regenerated with `python -m src.make_data data/acmemini_synthetic`.

## CSV contract

Provide these four UTF-8 CSV files with headers. Columns listed below are required unless marked optional.

| File | Fields | Key |
| --- | --- | --- |
| `invoices.csv` | `invoice_id, entity, vendor_id, po_id, line, sku, currency, qty, amount, channel, market` | `invoice_id` |
| `purchase_orders.csv` | `entity, po_id, line, vendor_id, sku, currency, qty, unit_price, erp` | `entity, po_id, line` |
| `receipts.csv` | `entity, po_id, line, receipt_id, accepted_qty` | `entity, po_id, line, receipt_id` |
| `labels.csv` | `invoice_id, mismatch`. The generator also writes an optional `case`. | `invoice_id` |

Use uppercase identifiers with letters, numbers, periods, underscores or hyphens, and uppercase three-letter currencies. Amounts are positive decimals with up to six decimal places and no grouping separators. Quantities are whole units. Accepted quantities may be zero. Include an invoice label for every row. Use `1` for an AP-confirmed mismatch and `0` for a cleared invoice. Leave out the corresponding PO or receipt when simulating a missing record. Each split requires both labels and enough suppliers to keep them separate.

The dataset spans five markets and both ERP shapes. Cases include partial deliveries, missing POs, incorrect currencies, price discrepancies and short receipts. The generator also simulates authorized price variances and prior duplicates. Those two conditions have no separate input record, so the score can miss a real issue or flag an authorized change. The optional case column is excluded from scoring.

## Document examples

The text PDF and `.eml` examples have one labeled field per line. The e-mail adapter reads a plain-text body. For this demo, the EDI examples use one EDIFACT-style INVOIC (BGM 380) or ORDERS (BGM 220) message and one LIN segment. `RFF+IA` carries Acme's entity, `RFF+ON` carries the invoice's PO reference, `RFF+ZZZ` carries market and `RFF+ER` carries ERP. The last two are local partner mappings. The reader accepts the delimiters in the examples and rejects repeated recognized fields. Full partner-specific EDI validation, interchange envelopes, scans, attachments, taxes, credits and multiline documents belong in the production adapters.
