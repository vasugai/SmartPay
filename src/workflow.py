"""Run the SmartPay approval workflow from a terminal."""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from src.intake import extract
from src.matching import match_invoice, train_model
from src.records import DATA_DIR, Invoice, identifier, load_dataset


PROMPT_VERSION = "dispute-v1"
DEFAULT_LLM = "llama3.1:latest"
ISSUES = {
    "missing_po": "missing purchase order",
    "vendor": "supplier information",
    "sku": "item code",
    "currency": "billing currency",
    "missing_receipt": "delivery paperwork",
    "short_receipt": "quantity received",
    "over_order": "quantity ordered",
    "amount": "invoice amount",
}


class State(TypedDict, total=False):
    plan: list[str]
    match: dict
    draft: str
    draft_source: str
    status: str


def vendor_wording(issue_codes, model_name):
    topics = ", ".join(ISSUES[code] for code in issue_codes)
    fields = {"opening": {"type": "string"}, "request": {"type": "string"}}
    payload = {
        "model": model_name,
        "prompt": (
            "Write two short sentences for a polite accounts payable email. "
            "The first says we are reviewing their invoice. The second asks the supplier to "
            f"confirm or clarify these topics: {topics}. "
            "Use one sentence per field. Do not include a greeting, links, "
            "numbers, placeholders, a payment promise, a signature, or new facts. "
            "Return JSON with string fields opening and request."
        ),
        "format": {"type": "object", "properties": fields, "required": list(fields),
                   "additionalProperties": False},
        "stream": False,
        "options": {"temperature": 0, "num_predict": 160},
    }
    request = Request(
        "http://127.0.0.1:11434/api/generate", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=90) as response:
        result = json.load(response)
    wording = json.loads(result["response"])
    if not isinstance(wording, dict) or wording.keys() != fields.keys():
        raise ValueError("Unexpected draft fields.")
    for sentence in wording.values():
        if (
            not isinstance(sentence, str)
            or not 5 <= len(sentence.strip()) <= 220
            or not re.fullmatch(r"[^\d\r\n@<>\[\]{}]+", sentence)
            or "://" in sentence
        ):
            raise ValueError("Unexpected draft wording.")
    return wording


def build_graph(invoice, data, model, threshold, llm_name=DEFAULT_LLM, draft_text=vendor_wording):
    def plan(_state):
        return {"plan": [
            "Check the referenced PO line and accepted receipts.",
            "Score the mismatch and collect evidence.",
            "Prepare the dispute or payment review and wait for an AP decision.",
        ]}

    def reconcile(_state):
        return {"match": match_invoice(invoice, data, model, threshold)}

    def draft(state):
        reasons = state["match"]["reasons"]
        if not reasons:
            return {"draft": "", "draft_source": "no_evidence"}
        try:
            wording = draft_text(reasons.keys(), llm_name)
        except (URLError, TimeoutError, ValueError, TypeError, KeyError, OSError):
            return {"draft": "", "draft_source": "llm_unavailable"}

        facts = "\n".join(f"- {fact}" for fact in reasons.values())
        return {
            "draft": (
                f"Subject: Review of invoice {invoice.invoice_id}\n\n"
                f"Hello,\n\n{wording['opening'].strip()}\n\n{facts}\n\n"
                f"{wording['request'].strip()}\n\nThanks,\nAcme Accounts Payable"
            ),
            "draft_source": llm_name,
        }

    def approve(state):
        decision = interrupt({
            "invoice_id": invoice.invoice_id, "route": state["match"]["route"],
            "plan": state["plan"], "match": state["match"], "draft": state.get("draft"),
            "draft_source": state.get("draft_source"),
            "amount": str(invoice.amount), "currency": invoice.currency,
        })
        if decision is not True:
            return {"status": "rejected"}
        if state["match"]["route"] == "payment_review":
            return {"status": "payment_approved"}
        if state.get("draft"):
            return {"status": "draft_approved"}
        return {"status": "manual_followup"}

    graph = StateGraph(State)
    graph.add_node("plan", plan)
    graph.add_node("reconcile", reconcile)
    graph.add_node("draft", draft)
    graph.add_node("approve", approve)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "reconcile")
    graph.add_conditional_edges(
        "reconcile", lambda state: state["match"]["route"],
        {"dispute_review": "draft", "payment_review": "approve"},
    )
    graph.add_edge("draft", "approve")
    graph.add_edge("approve", END)
    return graph.compile(checkpointer=InMemorySaver())


def store_event(path, run_id, invoice, data, state, reviewer, event):
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = state.get("draft") or ""
    timestamp = datetime.now(timezone.utc).isoformat()
    status = state.get("status", "awaiting_review")
    invoice_json = json.dumps(asdict(invoice), sort_keys=True, default=str)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS events (
            run_id TEXT, event TEXT, at TEXT, detail TEXT,
            PRIMARY KEY (run_id, event)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS payment_intents (
            entity TEXT, vendor_id TEXT, invoice_id TEXT,
            amount TEXT, currency TEXT, reviewer TEXT, run_id TEXT,
            PRIMARY KEY (entity, vendor_id, invoice_id)
        )""")
        if event == "decision" and status == "payment_approved":
            result = db.execute(
                "INSERT OR IGNORE INTO payment_intents VALUES (?, ?, ?, ?, ?, ?, ?)",
                (invoice.entity, invoice.vendor_id, invoice.invoice_id,
                 str(invoice.amount), invoice.currency, reviewer, run_id),
            )
            status = "payment_intent_queued" if result.rowcount == 1 else "payment_intent_already_exists"

        match = state["match"]
        detail = {
            "status": status, "invoice_id": invoice.invoice_id, "entity": invoice.entity,
            "route": match["route"], "score": match["score"], "threshold": match["threshold"],
            "reason_codes": list(match["reasons"]), "model_version": match["model_version"],
            "data_sha256": data.fingerprint,
            "invoice_sha256": hashlib.sha256(invoice_json.encode()).hexdigest(),
            "prompt_version": PROMPT_VERSION if state.get("draft_source") else None,
            "draft_source": state.get("draft_source"),
            "draft_sha256": hashlib.sha256(draft.encode()).hexdigest() if draft else None,
            "reviewer": reviewer if event == "decision" else None,
        }
        db.execute("INSERT INTO events VALUES (?, ?, ?, ?)", (run_id, event, timestamp, json.dumps(detail)))
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--invoice-id")
    source.add_argument("--invoice-file", type=Path)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--db", type=Path, default=Path("runs/smartpay.sqlite"))
    parser.add_argument("--reviewer", default="LOCAL-REVIEWER")
    parser.add_argument("--llm-model", default=DEFAULT_LLM)
    args = parser.parse_args()

    try:
        reviewer = identifier(args.reviewer.upper())
        data = load_dataset(args.data_dir)
        if args.invoice_file:
            document = extract(args.invoice_file)
            if document["document"] != "invoice":
                raise ValueError("The workflow requires an invoice.")
            invoice = Invoice.from_row(document)
        else:
            invoice = data.invoices.get(args.invoice_id)
            if invoice is None:
                raise ValueError(f"Unknown invoice ID: {args.invoice_id}")
        model, threshold, _ = train_model(data)
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))

    graph = build_graph(invoice, data, model, threshold, args.llm_model)
    run_id = uuid4().hex
    config = {"configurable": {"thread_id": run_id}}
    paused = graph.invoke({}, config)
    review = paused["__interrupt__"][0].value
    store_event(args.db, run_id, invoice, data, paused, reviewer, "paused")

    print(f"Invoice {review['invoice_id']} · {review['currency']} {review['amount']}")
    for step in review["plan"]:
        print(f"- {step}")
    print(f"Review: {review['route']} · mismatch score {review['match']['score']:.4f}")
    for reason in review["match"]["reasons"].values():
        print(f"- {reason}")
    if review["draft"]:
        print(f"\n{review['draft']}\n")
    elif review["route"] == "dispute_review":
        print("The draft is unavailable. Approval records a manual follow-up.")
    try:
        answer = input("Type approve to accept this review, or press Enter to reject: ")
    except EOFError:
        answer = ""
    approved = answer.strip() == "approve"
    completed = graph.invoke(Command(resume=approved), config)
    status = store_event(args.db, run_id, invoice, data, completed, reviewer, "decision")
    print(f"Result: {status}")


if __name__ == "__main__":
    main()
