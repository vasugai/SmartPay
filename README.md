# SmartPay AP

SmartPay AP is a local prototype for an Acme Manufacturing case study. Acme handles about a million supplier invoices a month across 25 countries. The demo follows one invoice from intake to an accounts payable (AP) decision. It checks the purchase order and goods receipts, then prepares a dispute draft or asks AP whether to queue a simulated payment.

## Run it

Use Python 3.12. Run these commands from the project folder.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m src.matching --output runs/evaluation.json
```

You can run the matcher and tests without an LLM. To try a live dispute draft, install [Ollama](https://ollama.com/download), start the app or run `ollama serve` in another terminal, and pull the model.

```sh
ollama pull llama3.1:latest
```

The workflow connects to Ollama on `127.0.0.1:11434`. You can select another installed model with `--llm-model` if it supports structured output. If drafting fails, AP still sees the mismatch evidence and can follow up manually.

## Try the demo

```sh
# Extract a purchase order from EDI.
python -m src.intake data/samples/order-0003.edi

# Review an invoice that bills EUR 3,724.39. The PO rate comes to EUR 3,325.35.
python -m src.workflow --invoice-file data/samples/invoice-0001.pdf

# Review a clean invoice.
python -m src.workflow --invoice-file data/samples/invoice-0002.eml

# Review an invoice for 83 units when the warehouse accepted 62.
python -m src.workflow --invoice-file data/samples/invoice-0003.edi
```

At the prompt, type `approve` or press Enter to reject. Approving a dispute records the draft decision. Approving a clean invoice adds one row to the simulated payment queue. Try approving the clean invoice twice to see the duplicate check. The audit log and queue are in `runs/smartpay.sqlite`. Use `--invoice-id` to pick a case from the CSVs or `--reviewer AP-DEMO` to label the decision in the log.

Run the checks with `python -m unittest discover -s tests -v`.

## Matching results

The matcher finds the PO line by legal entity, PO number and line number. It checks the supplier, item, currency, price and quantities against the PO and accepted receipts. A logistic regression model scores eight features from those checks. The workflow sends an invoice to dispute review if either the policy or model flags it. Every payment proposal still needs approval.

| Review signal | Precision | Recall | True positives | False positives | False negatives |
| --- | ---: | ---: | ---: | ---: | ---: |
| Logistic regression | 88.0% | 64.7% | 44 | 6 | 24 |
| Policy checks | 83.1% | 86.8% | 59 | 12 | 9 |
| Model or policy | 83.1% | 86.8% | 59 | 12 | 9 |

The test set has 240 invoices from held-out suppliers, including 68 labeled mismatches. Training used 720 rows. A separate set of 240 rows gave a score threshold of 0.90. The script picks the candidate with the best recall among those that reach 85% validation precision. If none reach that target, it picks the most precise candidate.

Policy caught 15 more mismatches than the model, and combining them caught no additional cases. The proposed pilot therefore keeps policy in charge and records model scores for comparison. Past postings and variance approvals would help explain cases the two methods missed.

## Data and scope

The original AcmeMini files were unavailable. The included substitute contains 1,200 synthetic invoices from 120 suppliers. To use other data, map it to the [CSV format](data/README.md) and pass `--data-dir PATH` to the matcher or workflow.

The evaluation starts with normalized rows. Six separate documents exercise intake for both invoices and POs. They use labeled digital PDFs, plain-text e-mail and a small EDI partner profile. The demo assumes one line per invoice, positive net prices and quantities, and receipts available when AP reviews the invoice. Reconciliation uses the PO and receipt CSVs as its ERP snapshot.

The demo runs locally and records decisions in SQLite. A review must finish in the same terminal session. The architecture covers image OCR, live SAP and Oracle connections, authenticated review, vendor mail and payment release. Before release, the ERP service would reread the records and check prior invoices and remaining quantities.

## Deliverables

| ID | File |
| --- | --- |
| D1 | [Architecture deck](docs/D1-architecture.pptx), 9 slides |
| D2 | [Matching script](src/matching.py) and [full evaluation](docs/evaluation.json) |
| D3 | [Workflow sketch](docs/D3-agent-workflow.md) and [LangGraph implementation](src/workflow.py) |
| D4 | [Responsible AI brief](docs/D4-responsible-ai.pptx), 2 slides |
| D6 | This README and the [data guide](data/README.md) |

## Dependencies and licenses

[LangGraph](https://github.com/langchain-ai/langgraph) is MIT. [scikit-learn](https://github.com/scikit-learn/scikit-learn) and [pypdf](https://github.com/py-pdf/pypdf) use BSD-3-Clause. The optional [Ollama runtime](https://github.com/ollama/ollama) is MIT. The separately downloaded [Llama 3.1 model](https://ollama.com/library/llama3.1) uses the [Llama 3.1 Community License](https://github.com/meta-llama/llama-models/blob/main/models/llama3_1/LICENSE). [Humanizer](https://github.com/blader/humanizer) (MIT) informed the prose edit.
