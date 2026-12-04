# D3 · Reconciliation workflow

[Run it from the README](../README.md#walkthrough) or read the actual graph in [src/workflow.py](../src/workflow.py). The scoring tool is [match_invoice](../src/matching.py), the same matcher used by the D2 evaluation.

```mermaid
flowchart LR
    A["Plan the reconciliation"] --> B["Call PO/GRN matching tool"]
    B -->|"Policy finding or score flag"| C["Draft from evidence when available"]
    B -->|"Clear"| D["Pause for AP review"]
    C --> D
    D -->|"Approve clean invoice"| E["Queue simulated payment intent"]
    D -->|"Approve dispute"| F["Record draft or manual follow-up"]
    D -->|"Reject"| G["Record rejection"]
```

The planner lists the three steps the graph will take. This case has a known order of work, so the plan is fixed in code. The model calculates an invoice score and returns field-level evidence. Missing or inconsistent ERP evidence is enough to require a dispute review even if the score is low. A high score with no specific evidence goes to manual follow-up.

On a dispute with evidence, Ollama writes an opening and a request from approved issue categories such as “invoice amount” or “quantity received.” Python adds invoice references and ERP facts to the template. This keeps raw e-mail, PDF and EDI text out of the prompt, along with supplier contact information and financial values. The LLM has no registered tools or route control. The model output has two bounded text fields. If the LLM fails, AP can continue with the evidence and a manual follow-up.

The approval node pauses with the plan, result, evidence and any draft. The graph resumes on the same LangGraph thread after the reviewer responds.

```python
config = {"configurable": {"thread_id": run_id}}
paused = graph.invoke({}, config)
review = paused["__interrupt__"][0].value

# Display review in the AP screen or terminal before collecting the decision.
completed = graph.invoke(Command(resume=approved), config)
```

`approved` must be the Boolean `True` to approve. The terminal maps the explicit word `approve` to that Boolean. A dispute decision can record a draft approval or a manual follow-up. A payment intent requires the payment route and an approval. The local queue uses entity, supplier and invoice ID as its uniqueness key. The decision audit and queue insert share one transaction. There is no mail sender or payment connector in the demo.

LangGraph fits this process because the routes and checkpoints are explicit and a review can resume the same workflow. AutoGen and CrewAI support collaboration between agents. Here the ERP lookup and the decision gate already have specific owners, and the only task that needs generation is the draft.

In production, the reviewer signs in with the AP role and approves a specific invoice/evidence version. Regional durable checkpoints replace the in-memory demo state. The authorized payment service rereads the ERP before proposing payment and checks open balance, prior invoices, quantities, thresholds and permissions. The legal entity's SAP or Oracle workflow owns payment release, including any second approval. The draft remains in the AP review interface until an authorized reviewer submits it through the mail workflow.

[LangGraph graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) and [interrupt documentation](https://docs.langchain.com/oss/python/langgraph/interrupts).
