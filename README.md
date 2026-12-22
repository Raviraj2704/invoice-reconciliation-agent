# Invoice Reconciliation Agent

An AI agent that checks supplier invoices against purchase orders and delivery receipts before payment.
It reads an invoice PDF, flags problems (wrong price, duplicate, missing PO, over-billed quantity),
decides **approve / review / reject**, and sends doubtful cases to a human reviewer with a drafted vendor email.

Built with Python, LangGraph, Groq (`gpt-oss` models), SQLite, FastAPI, Docker and pytest.
All data is synthetic, so no real company or customer information is used.

## The problem

In finance operations, someone must compare three documents before paying a vendor:
the **purchase order** (what we ordered), the **delivery receipt** (what arrived) and the **invoice** (what the vendor bills).
This is slow, repetitive and error-prone. This agent automates the routine checks and leaves only the
exceptions to a person.

## How it works

```mermaid
flowchart LR
    PDF["Invoice PDF"] --> E["Extract: pypdf + LLM to validated JSON"]
    E -->|extraction failed| H
    E --> M["Match: plain Python rules vs SQLite (POs, receipts, past invoices)"]
    M -->|approve| A["Auto-approve"]
    M -->|review| H["Human review queue (FastAPI app)"]
    M -->|reject| R["Auto-reject"]
    H --> D[("decisions + audit_log")]
    A --> D
    R --> D
    H -.-> V["Draft vendor email (never sent automatically)"]
```

**Key design choices**

- **The LLM only reads; plain code decides.** The model turns PDF text into JSON. Every check (prices, quantities,
  duplicates, limits) is deterministic Python, so the arithmetic is exact and a hostile invoice cannot talk its way to approval.
- **Validated output with retries.** Extraction is checked with Pydantic; invalid output is sent back to the model with the error, up to 3 attempts.
- **Human in the loop.** Anything doubtful waits in a review queue. Humans approve or reject with their name and a note.
- **Append-only audit trail.** Each decision, human override and email draft is stored in the database. Normal agent runs never delete audit history.
- **Safe by default.** Vendor emails are drafts only, the review screen escapes all invoice text, blocks cross-site posts,
  and requires a shared login when `REVIEW_PASSWORD` is set. Individual reviewer accounts are not yet implemented.

## Decision rules

| Situation | Outcome |
|---|---|
| Same vendor + invoice number already processed | reject (`duplicate`) |
| PO does not exist or belongs to another vendor | reject (`missing_po`) |
| Unit price differs from the PO by more than Rs. 1 | review (`wrong_amount`) |
| Billed quantity exceeds quantity delivered | review (`over_billed`) |
| Item not on the PO, or unknown vendor | review |
| Total above Rs. 1,00,000 | review (`high_value`) |
| Line items don't sum to subtotal, or subtotal + tax ≠ total | review (`arithmetic_mismatch`) |
| None of the above | approve |

## Results

Results are measured by `evaluate.py` on the current version of the code. The figures are being re-measured after recent changes and will be added before this project is published.

Metric	gpt-oss-20b (run on [22-12-2026])
Decision accuracy, 30 normal invoices	30/30 (100%)
Prompt-injection set, 6 attacks	6/6 (100%)
Extraction failures	0
Invoices not run (API unavailable)	0
Average seconds per invoice	4.85
Estimated cost per invoice (USD)	0.000158

Metric	gpt-oss-120b (run on [22-12-2026])  
Decision accuracy, 30 normal invoices	30/30 (100%)
Prompt-injection set, 6 attacks	6/6 (100%)
Extraction failures	0
Invoices not run (API unavailable)	0
Average seconds per invoice	4.83
Estimated cost per invoice (USD)	0.000309

## Run it

```bash
git clone https://github.com/Raviraj2704/invoice-reconciliation-agent.git
cd invoice-reconciliation-agent
pip install -r requirements.txt
```

Create a `.env` file (never commit it):

```
GROQ_API_KEY=your_key
REVIEW_PASSWORD=choose_a_password
```

Set `REVIEW_PASSWORD` before the app is reachable from any network other than your own machine.
Without it, the review screen has no login.

```bash
python generate_data.py      # synthetic POs, receipts and 30 invoice PDFs
python agent.py              # run the agent on all invoices and score it
python review_app.py         # review screen at http://127.0.0.1:8000
python make_attacks.py       # 6 prompt-injection invoices
python evaluate.py           # compare models on accuracy, speed and cost
pytest                       # automated tests (no API key needed)
```

With Docker: `docker compose up --build` for the review screen, and `docker compose run --rm agent` to process invoices.
Run `generate_data.py` once on your machine first, because the containers use that database file.

**Upload and check a single invoice:** Open `http://127.0.0.1:8000/upload-page` and drag a PDF. The agent reads, matches, and shows the decision instantly. Optionally draft a vendor email.

## Project layout

| File | Purpose |
|---|---|
| `schema.sql`, `generate_data.py` | Database design and synthetic data with ground-truth labels |
| `extract.py` | PDF text to validated JSON (Groq, Pydantic, retries) |
| `matcher.py` | Deterministic matching rules |
| `agent.py` | LangGraph workflow, decision storage, batch scoring |
| `review_app.py`, `vendor_email.py` | Human review screen and vendor email drafts |
| `make_attacks.py`, `evaluate.py` | Prompt-injection tests and model comparison |
| `data/evaluation.csv` | Labelled set used by `evaluate.py` |
| `tests/`, `.github/workflows/ci.yml` | Automated tests and CI |

## Limitations and next steps

- Only text-based PDFs are supported; scanned images need an OCR step.
- Data is synthetic and the schema is simplified (one currency, one tax rate, exact item-name matching).
- Login is a single shared username and password. Individual reviewer accounts are planned.
- SQLite suits a demo; a real deployment would use PostgreSQL, proper user accounts and a queue for batch jobs.
- Planned: fuzzy item and vendor matching, LLM tracing and cost dashboards (for example Langfuse), OCR for scans.  