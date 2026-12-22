"""Step 6: the LangGraph agent.

Flow:  extract -> match -> route -> approve | human_queue | reject -> END
       (if extraction fails: extract -> failed -> END, sent to a human)

Every invoice gets a row in `decisions` and entries in `audit_log`.

Run:  python agent.py             (all 30 PDFs, then scores against data/labels.csv)
      python agent.py --limit 5   (quick test)
"""
import argparse
import csv
import os
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import text

from db import session_scope
from extract import (ExtractionError, PAUSE_SECONDS, PDF_DIR, ROOT,
                     extract_invoice, load_labels, read_pdf_text)
from matcher import match_invoice

RESULTS_PATH = ROOT / "data" / "results.csv"


class State(TypedDict, total=False):
    pdf: str
    invoice: dict
    outcome: str
    flags: list
    explanation: str
    error: str


# ---------- value helpers ----------

def _date(value):
    """Convert the ISO date string from the extractor into a date for the DATE column."""
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _money(value):
    """Store money as Decimal so NUMERIC(14,2) columns get exact values."""
    return None if value is None else Decimal(str(value))


# ---------- database helpers ----------

def reset_run_data(session):
    """Clear earlier agent results but keep the seeded 'previously processed' invoices.

    audit_log is never deleted here: it is the permanent record of every decision.
    Use this only in tests and evaluate.py, never in the normal agent run.
    """
    session.execute(text(
        "DELETE FROM invoice_lines WHERE invoice_id IN "
        "(SELECT id FROM invoices WHERE source_file != 'previously_processed')"
    ))
    session.execute(text("DELETE FROM decisions"))
    session.execute(text("DELETE FROM invoices WHERE source_file != 'previously_processed'"))
    session.commit()


def log(session, invoice_id, step, detail):
    session.execute(
        text("INSERT INTO audit_log (invoice_id, step, detail) VALUES (:invoice_id, :step, :detail)"),
        {"invoice_id": invoice_id, "step": step, "detail": detail},
    )


def store_invoice(session, inv, filename):
    """Return the invoice id, inserting the invoice if it is new."""
    if inv is None:  # extraction failed: keep a placeholder so the decision has a home
        inv = {"invoice_number": f"UNREADABLE-{filename}", "vendor": None, "po_number": None,
               "invoice_date": None, "tax": None, "total": None, "lines": []}
    vendor_id = session.execute(
        text("SELECT id FROM vendors WHERE name = :name"), {"name": inv["vendor"]}
    ).scalar()
    existing = session.execute(
        text("SELECT id FROM invoices "
             "WHERE vendor_id IS NOT DISTINCT FROM :vendor_id AND invoice_number = :number"),
        {"vendor_id": vendor_id, "number": inv["invoice_number"]},
    ).scalar()
    if existing is not None:
        return existing
    invoice_id = session.execute(
        text("INSERT INTO invoices (invoice_number, vendor_id, po_number, invoice_date, tax, total, source_file) "
             "VALUES (:number, :vendor_id, :po_number, :invoice_date, :tax, :total, :source_file) "
             "RETURNING id"),
        {"number": inv["invoice_number"], "vendor_id": vendor_id, "po_number": inv["po_number"],
         "invoice_date": _date(inv["invoice_date"]), "tax": _money(inv["tax"]),
         "total": _money(inv["total"]), "source_file": filename},
    ).scalar_one()
    for line in inv["lines"]:
        session.execute(
            text("INSERT INTO invoice_lines (invoice_id, item, quantity, unit_price) "
                 "VALUES (:invoice_id, :item, :quantity, :unit_price)"),
            {"invoice_id": invoice_id, "item": line["item"], "quantity": line["quantity"],
             "unit_price": _money(line["unit_price"])},
        )
    return invoice_id


def record(session, state, outcome, decided_by):
    """Store the invoice, its decision and an audit entry. Returns the decision id."""
    filename = Path(state["pdf"]).name
    invoice_id = store_invoice(session, state.get("invoice"), filename)
    decision_id = session.execute(
        text("INSERT INTO decisions (invoice_id, outcome, flags, explanation, decided_by) "
             "VALUES (:invoice_id, :outcome, :flags, :explanation, :decided_by) RETURNING id"),
        {"invoice_id": invoice_id, "outcome": outcome,
         "flags": ",".join(state.get("flags", [])),
         "explanation": state.get("explanation", ""),
         "decided_by": decided_by},
    ).scalar_one()
    log(session, invoice_id, "decide", f"{filename}: {outcome} ({decided_by})")
    session.commit()
    return decision_id


# ---------- the graph ----------

def build_graph(session, extract_fn):
    """extract_fn(pdf_path) -> invoice dict. Passed in so it can be swapped in tests."""

    def extract_node(state):
        try:
            return {"invoice": extract_fn(state["pdf"])}
        except ExtractionError as err:  # unusable model output: a human reviews it
            return {"error": str(err)}

    def failed_node(state):
        state = {**state, "flags": ["extraction_failed"],
                 "explanation": f"Could not extract the invoice: {state['error']}"}
        record(session, state, "review", "pending_human")
        return {"outcome": "review", "flags": state["flags"], "explanation": state["explanation"]}

    def match_node(state):
        result = match_invoice(session, state["invoice"])
        return {"outcome": result["outcome"], "flags": result["flags"], "explanation": result["explanation"]}

    def approve_node(state):
        record(session, state, "approve", "agent")
        return {}

    def human_queue_node(state):
        record(session, state, "review", "pending_human")  # a person approves this in a later step
        return {}

    def reject_node(state):
        record(session, state, "reject", "agent")
        return {}

    g = StateGraph(State)
    g.add_node("extract", extract_node)
    g.add_node("failed", failed_node)
    g.add_node("match", match_node)
    g.add_node("approve", approve_node)
    g.add_node("human_queue", human_queue_node)
    g.add_node("reject", reject_node)

    g.add_edge(START, "extract")
    g.add_conditional_edges(
        "extract", lambda s: "failed" if s.get("error") else "match",
        {"failed": "failed", "match": "match"},
    )
    g.add_conditional_edges(
        "match", lambda s: s["outcome"],
        {"approve": "approve", "review": "human_queue", "reject": "reject"},
    )
    for node in ("failed", "approve", "human_queue", "reject"):
        g.add_edge(node, END)
    return g.compile()


# ---------- batch run ----------

def run_batch(graph, pdfs, labels, pause=0, max_attempts=3):
    rows = []
    for pdf in pdfs:
        final = None
        for attempt in range(1, max_attempts + 1):
            try:
                final = graph.invoke({"pdf": str(pdf)})
                break
            except Exception as err:
                message = str(err)
                if "requests per day" in message:
                    raise SystemExit(
                        "Daily request limit reached for this model. "
                        "Stop here and rerun after the limit resets."
                    )
                print(f"  retry {attempt}/{max_attempts} for {pdf.name}: {type(err).__name__}")
                time.sleep(20 * attempt)

        label = labels[pdf.name]
        if final is None:
            # Still unavailable after retries: not scored, so it can't count as a model mistake
            rows.append({
                "file": pdf.name,
                "expected": label["expected_outcome"],
                "got": "not_run",
                "flags": "",
                "outcome_ok": False,
                "flags_ok": False,
                "explanation": "API unavailable after retries; not scored",
            })
            print(f"NOT RUN {pdf.name}: API unavailable")
            continue

        expected_flags = [f for f in label["expected_flags"].split(",") if f]
        row = {
            "file": pdf.name,
            "expected": label["expected_outcome"],
            "got": final["outcome"],
            "flags": ",".join(final.get("flags", [])),
            "outcome_ok": final["outcome"] == label["expected_outcome"],
            "flags_ok": all(f in final.get("flags", []) for f in expected_flags),
            "explanation": final.get("explanation", ""),
        }
        rows.append(row)
        mark = "ok " if row["outcome_ok"] and row["flags_ok"] else "BAD"
        print(f"{mark} {pdf.name}: expected {row['expected']}, got {row['got']} [{row['flags']}]")
        if pause:
            time.sleep(pause)
    return rows


def print_summary(rows):
    n = len(rows)
    outcome_hits = sum(r["outcome_ok"] for r in rows)
    flag_hits = sum(r["flags_ok"] for r in rows)
    print("\n--- Summary ---")
    print(f"Decision accuracy: {outcome_hits}/{n} ({100 * outcome_hits / n:.0f}%)")
    print(f"Expected flags found: {flag_hits}/{n} ({100 * flag_hits / n:.0f}%)")
    bad = [r for r in rows if not (r["outcome_ok"] and r["flags_ok"])]
    for r in bad:
        print(f"  check {r['file']}: expected {r['expected']}, got {r['got']} [{r['flags']}] - {r['explanation']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    from dotenv import load_dotenv
    from groq import Groq

    load_dotenv(ROOT / ".env")
    if not os.getenv("GROQ_API_KEY"):
        sys.exit("GROQ_API_KEY not found in .env")
    client = Groq(api_key=os.environ["GROQ_API_KEY"])

    def extract_fn(path):
        inv, _ = extract_invoice(client, read_pdf_text(path))
        return inv.model_dump(mode="json")

    pdfs = sorted(PDF_DIR.glob("*.pdf"))
    if args.limit:
        pdfs = pdfs[: args.limit]
    if not pdfs:
        sys.exit("No PDFs found. Run generate_data.py first.")

    labels = load_labels()
    with session_scope() as session:
        graph = build_graph(session, extract_fn)
        rows = run_batch(graph, pdfs, labels, pause=PAUSE_SECONDS)

    with open(RESULTS_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print_summary(rows)
    print(f"\nDetails saved to {RESULTS_PATH}")


if __name__ == "__main__":
    main()