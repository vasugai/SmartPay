import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from langgraph.types import Command

from src.intake import extract
from src.matching import evaluate, split_invoices, train_model
from src.records import DATA_DIR, load_dataset
from src.workflow import build_graph, store_event


class SmartPayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_dataset(DATA_DIR)
        cls.model, cls.threshold, _ = train_model(cls.data)

    def test_both_document_types_in_each_channel(self):
        for number, extension in enumerate(("pdf", "eml", "edi"), start=1):
            for prefix, kind, key in (
                ("invoice", "invoice", "invoice_id"), ("order", "purchase_order", "po_id")
            ):
                with self.subTest(extension=extension, kind=kind):
                    row = extract(Path(f"data/samples/{prefix}-{number:04}.{extension}"))
                    self.assertEqual(row["document"], kind)
                    self.assertEqual(row[key], f"{'INV' if prefix == 'invoice' else 'PO'}-{number:04}")

    def test_supplier_holdout_and_positive_metrics(self):
        splits = split_invoices(self.data)
        suppliers = [
            {
                self.data.orders[row.po_key].vendor_id if row.po_key in self.data.orders else row.vendor_id
                for row in split
            }
            for split in splits
        ]
        self.assertFalse(suppliers[0] & suppliers[1] or suppliers[1] & suppliers[2] or suppliers[0] & suppliers[2])
        results = evaluate(self.data)["holdout_model"]
        self.assertEqual(results["count"], sum(results[key] for key in ("tp", "fp", "tn", "fn")))
        self.assertAlmostEqual(results["precision"], results["tp"] / (results["tp"] + results["fp"]), places=4)
        self.assertAlmostEqual(results["recall"], results["tp"] / (results["tp"] + results["fn"]), places=4)

    def test_draft_uses_only_issue_codes_and_cannot_queue_payment(self):
        invoice = self.data.invoices["INV-0001"]
        received = []

        def writer(codes, model_name):
            received.extend(codes)
            return {"opening": "We are reviewing this invoice.", "request": "Could you confirm the amount?"}

        graph = build_graph(invoice, self.data, self.model, self.threshold, draft_text=writer)
        config = {"configurable": {"thread_id": "dispute"}}
        paused = graph.invoke({}, config)
        self.assertIn("EUR 3325.35", paused["__interrupt__"][0].value["draft"])
        self.assertEqual(received, ["amount"])
        complete = graph.invoke(Command(resume=True), config)
        self.assertEqual(complete["status"], "draft_approved")

    def test_llm_failure_keeps_dispute_in_manual_review(self):
        invoice = self.data.invoices["INV-0001"]

        def unavailable(_codes, _model):
            raise TimeoutError

        graph = build_graph(invoice, self.data, self.model, self.threshold, draft_text=unavailable)
        config = {"configurable": {"thread_id": "unavailable"}}
        paused = graph.invoke({}, config)
        self.assertEqual(paused["draft_source"], "llm_unavailable")
        self.assertEqual(graph.invoke(Command(resume=True), config)["status"], "manual_followup")

    def test_payment_requires_boolean_approval_and_is_deduplicated(self):
        invoice = self.data.invoices["INV-0002"]
        graph = build_graph(invoice, self.data, self.model, self.threshold)
        cases = [
            ("reject", "approve", "rejected"),
            ("approve", True, "payment_intent_queued"),
            ("repeat", True, "payment_intent_already_exists"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.sqlite"
            for run_id, approval, expected in cases:
                config = {"configurable": {"thread_id": run_id}}
                paused = graph.invoke({}, config)
                self.assertEqual(paused["__interrupt__"][0].value["route"], "payment_review")
                store_event(path, run_id, invoice, self.data, paused, "TEST", "paused")
                done = graph.invoke(Command(resume=approval), config)
                status = store_event(path, run_id, invoice, self.data, done, "TEST", "decision")
                self.assertEqual(status, expected)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM payment_intents").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 6)
