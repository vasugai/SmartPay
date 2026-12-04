"""Score invoice mismatches and keep payment checks separate from the score."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, precision_score, recall_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from src.records import DATA_DIR, Dataset, Invoice, load_dataset


MODEL_VERSION = "po-grn-logistic-v1"
AMOUNT_TOLERANCE = Decimal("0.01")
AMOUNT_FLOOR = Decimal("0.05")


@dataclass
class Comparison:
    features: list[float]
    reasons: dict[str, str]


def compare(invoice: Invoice, data: Dataset):
    order = data.orders.get(invoice.po_key)
    if order is None:
        return Comparison([1, 0, 0, 0, 0, 0, 0, 0], {
            "missing_po": f"PO line {invoice.po_id}/{invoice.line} was not found.",
        })

    received = data.receipts.get(invoice.po_key, 0)
    excess = max(invoice.qty - order.qty, 0)
    shortage = max(invoice.qty - received, 0)
    expected = order.unit_price * invoice.qty
    currency_differs = invoice.currency != order.currency
    amount_gap = abs(invoice.amount - expected) if not currency_differs else Decimal(0)
    vendor_differs = invoice.vendor_id != order.vendor_id
    sku_differs = invoice.sku != order.sku
    reasons = {}

    if vendor_differs:
        reasons["vendor"] = "The supplier ID differs from the purchase order."
    if sku_differs:
        reasons["sku"] = f"The invoice lists {invoice.sku}; the PO line lists {order.sku}."
    if currency_differs:
        reasons["currency"] = f"The invoice uses {invoice.currency}; the PO uses {order.currency}."
    if received == 0:
        reasons["missing_receipt"] = "There is no accepted receipt quantity for this line."
    elif shortage:
        reasons["short_receipt"] = f"The invoice bills {invoice.qty} units; {received} were accepted."
    if excess:
        reasons["over_order"] = f"The invoice bills {invoice.qty} units; the PO covers {order.qty}."
    if amount_gap > max(AMOUNT_FLOOR, expected * AMOUNT_TOLERANCE):
        reasons["amount"] = (
            f"The invoice bills {invoice.currency} {invoice.amount:.2f}. "
            f"The PO rate × billed quantity gives {invoice.currency} {expected:.2f}."
        )

    features = [
        0, int(vendor_differs), int(sku_differs), int(currency_differs), int(received == 0),
        min(excess / order.qty, 1), shortage / invoice.qty, float(min(amount_gap / expected, 1)),
    ]
    return Comparison(features, reasons)


def split_invoices(data):
    rows = sorted(data.invoices.values(), key=lambda row: row.invoice_id)

    def split(invoices, fraction, seed):
        # Wrong-vendor claims are grouped with their authoritative PO supplier.
        groups = [
            data.orders[row.po_key].vendor_id if row.po_key in data.orders else row.vendor_id
            for row in invoices
        ]
        if len(set(groups)) < 2:
            raise ValueError("The dataset needs multiple suppliers in each split.")
        splitter = GroupShuffleSplit(n_splits=1, test_size=fraction, random_state=seed)
        left, right = next(splitter.split(invoices, groups=groups))
        return [invoices[i] for i in left], [invoices[i] for i in right]

    development, test = split(rows, 0.20, 24)
    train, validation = split(development, 0.25, 25)
    for part in (train, validation, test):
        if {data.labels[row.invoice_id] for row in part} != {0, 1}:
            raise ValueError("Train, validation and test must each contain both classes.")
    return train, validation, test


def feature_rows(invoices, data):
    return [compare(invoice, data).features for invoice in invoices]


def labels(invoices, data):
    return [data.labels[invoice.invoice_id] for invoice in invoices]


def metrics(actual, predicted):
    tn, fp, fn, tp = confusion_matrix(actual, predicted, labels=[0, 1]).ravel()
    return {
        "count": len(actual),
        "positives": int(tp + fn),
        "precision": round(precision_score(actual, predicted, zero_division=0), 4),
        "recall": round(recall_score(actual, predicted, zero_division=0), 4),
        "tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp),
    }


def train_model(data):
    train, validation, test = split_invoices(data)
    model = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced"))
    model.fit(feature_rows(train, data), labels(train, data))
    scores = model.predict_proba(feature_rows(validation, data))[:, 1]
    actual = labels(validation, data)
    thresholds = [0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90]

    def threshold_key(threshold):
        predicted = scores >= threshold
        precision = precision_score(actual, predicted, zero_division=0)
        recall = recall_score(actual, predicted, zero_division=0)
        if precision >= 0.85:
            return True, recall, precision, threshold
        return False, precision, precision, threshold

    threshold = max(thresholds, key=threshold_key)
    return model, threshold, (train, validation, test)


def match_invoice(invoice, data, model, threshold):
    comparison = compare(invoice, data)
    score = float(model.predict_proba([comparison.features])[0, 1])
    needs_review = bool(comparison.reasons) or score >= threshold
    return {
        "score": round(score, 4),
        "threshold": threshold,
        "reasons": comparison.reasons,
        "route": "dispute_review" if needs_review else "payment_review",
        "model_version": MODEL_VERSION,
    }


def evaluate(data):
    model, threshold, (train, validation, test) = train_model(data)
    scores = model.predict_proba(feature_rows(test, data))[:, 1]
    predicted = scores >= threshold
    rules = [bool(compare(invoice, data).reasons) for invoice in test]
    review = [flag or bool(rule) for flag, rule in zip(predicted, rules)]
    actual = labels(test, data)
    by_channel = defaultdict(list)
    for invoice, truth, estimate in zip(test, actual, predicted):
        by_channel[invoice.channel].append((truth, estimate))
    return {
        "model": MODEL_VERSION,
        "data_sha256": data.fingerprint,
        "split": {"train": len(train), "validation": len(validation), "test": len(test)},
        "threshold": threshold,
        "holdout_model": metrics(actual, predicted),
        "holdout_policy": metrics(actual, rules),
        "holdout_workflow": metrics(actual, review),
        "model_by_channel": {
            channel: metrics(*zip(*pairs)) for channel, pairs in sorted(by_channel.items())
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--output", type=Path, help="Optional path for evaluation JSON")
    args = parser.parse_args()

    try:
        data = load_dataset(args.data_dir)
        report = json.dumps(evaluate(data), indent=2)
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
    print(report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
