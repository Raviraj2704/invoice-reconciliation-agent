"""Step 5: rule-based invoice matching. Plain Python, no LLM, so the maths is exact.

match_invoice(session, invoice) -> {"outcome": approve|review|reject, "flags": [...], "explanation": "..."}

Checks:
  duplicate      same vendor + invoice number already in the invoices table
  missing_po     PO number not found, or it belongs to a different vendor
  wrong_amount   invoiced unit price differs from the PO price by more than PRICE_TOLERANCE
  over_billed    invoiced quantity is more than the quantity delivered
  item_not_on_po invoiced item does not exist on the PO
  unknown_vendor vendor name not in the vendors table
  high_value     invoice total above HIGH_VALUE_LIMIT
  arithmetic_mismatch line items or totals do not add up

Outcome: reject if duplicate or missing_po; review if any other flag; else approve.
"""
from sqlalchemy import text

from extract import arithmetic_warnings

HIGH_VALUE_LIMIT = 100000
PRICE_TOLERANCE = 1.0
REJECT_FLAGS = {"duplicate", "missing_po"}


def money(x):
    return f"Rs. {x:,.2f}"


def _one(session, sql, **params):
    return session.execute(text(sql), params).first()


def _all(session, sql, **params):
    return session.execute(text(sql), params).all()


def match_invoice(session, inv):
    flags, notes = [], []

    row = _one(session, "SELECT id FROM vendors WHERE name = :name", name=inv["vendor"])
    vendor_id = row[0] if row else None
    if vendor_id is None:
        flags.append("unknown_vendor")
        notes.append(f"Vendor '{inv['vendor']}' is not in the vendor list.")

    # Duplicate check
    if vendor_id is not None:
        dup = _one(
            session,
            "SELECT 1 FROM invoices WHERE vendor_id = :vendor_id AND invoice_number = :number",
            vendor_id=vendor_id,
            number=inv["invoice_number"],
        )
        if dup:
            flags.append("duplicate")
            notes.append(f"Invoice {inv['invoice_number']} from {inv['vendor']} was already processed.")

    # PO check
    po = _one(
        session,
        "SELECT id, vendor_id FROM purchase_orders WHERE po_number = :po_number",
        po_number=inv["po_number"],
    )
    if po is None:
        flags.append("missing_po")
        notes.append(f"PO {inv['po_number']} does not exist.")
    elif vendor_id is not None and po[1] != vendor_id:
        flags.append("missing_po")
        notes.append(f"PO {inv['po_number']} belongs to a different vendor.")
    else:
        po_id = po[0]
        ordered = {
            item: price
            for item, price in _all(
                session, "SELECT item, unit_price FROM po_lines WHERE po_id = :po_id", po_id=po_id
            )
        }
        received = {
            item: qty
            for item, qty in _all(
                session,
                "SELECT rl.item, SUM(rl.quantity_received) FROM receipt_lines rl "
                "JOIN delivery_receipts dr ON dr.id = rl.receipt_id "
                "WHERE dr.po_id = :po_id GROUP BY rl.item",
                po_id=po_id,
            )
        }
        for line in inv["lines"]:
            name = line["item"]
            if name not in ordered:
                flags.append("item_not_on_po")
                notes.append(f"'{name}' is not on PO {inv['po_number']}.")
                continue
            if abs(line["unit_price"] - float(ordered[name])) > PRICE_TOLERANCE:
                flags.append("wrong_amount")
                notes.append(
                    f"'{name}' billed at {money(line['unit_price'])} but PO price is {money(float(ordered[name]))}."
                )
            got = int(received.get(name, 0) or 0)
            if line["quantity"] > got:
                flags.append("over_billed")
                notes.append(f"'{name}': billed {line['quantity']} but only {got} delivered.")

        # Arithmetic check runs once per invoice, not once per line
        warnings = arithmetic_warnings(inv)
        if warnings:
            flags.append("arithmetic_mismatch")
        for w in warnings:
            notes.append(f"Arithmetic issue: {w}")

    if inv["total"] > HIGH_VALUE_LIMIT:
        flags.append("high_value")
        notes.append(f"Total {money(inv['total'])} is above the {money(HIGH_VALUE_LIMIT)} approval limit.")

    flags = list(dict.fromkeys(flags))  # remove repeats, keep order
    if REJECT_FLAGS & set(flags):
        outcome = "reject"
    elif flags:
        outcome = "review"
    else:
        outcome = "approve"

    return {
        "outcome": outcome,
        "flags": flags,
        "explanation": " ".join(notes) if notes else "All checks passed.",
    }