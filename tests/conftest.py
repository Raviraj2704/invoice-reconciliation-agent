"""Shared test fixtures.

Every test runs against TEST_DATABASE_URL (a separate Neon branch). The guard below
stops the suite if that URL is missing or matches the main database.
"""
import os
import sys
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_env = dotenv_values(ROOT / ".env")
_main_url = _env.get("DATABASE_URL")
_test_url = _env.get("TEST_DATABASE_URL")

if not _test_url:
    raise RuntimeError("TEST_DATABASE_URL is missing from .env. Tests will not run against the main database.")
if _test_url == _main_url:
    raise RuntimeError("TEST_DATABASE_URL must be a different database from DATABASE_URL. Stopping to protect your data.")

# Set before any test module imports db.py, so the app code also uses the test branch.
os.environ["DATABASE_URL"] = _test_url

TABLES = [
    "audit_log", "decisions", "invoice_lines", "invoices", "receipt_lines",
    "delivery_receipts", "po_lines", "purchase_orders", "vendors",
]

engine = create_engine(_test_url, pool_pre_ping=True)
TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _seed(session):
    """The same hand-made data the old SQLite fixture used, with explicit ids."""
    session.execute(text(
        "INSERT INTO vendors (id, name, email) VALUES "
        "(1, 'Acme Supplies', 'ap@acme.example'), (2, 'Beta Traders', 'ap@beta.example')"
    ))
    session.execute(text(
        "INSERT INTO purchase_orders (id, po_number, vendor_id, order_date) "
        "VALUES (1, 'PO-1001', 1, '2026-08-01')"
    ))
    session.execute(text(
        "INSERT INTO po_lines (po_id, item, quantity, unit_price) "
        "VALUES (1, 'Laptop', 10, 50000.00), (1, 'Mouse', 5, 500.00)"
    ))
    session.execute(text(
        "INSERT INTO delivery_receipts (id, po_id, received_date) VALUES (1, 1, '2026-08-08')"
    ))
    session.execute(text(
        "INSERT INTO receipt_lines (receipt_id, item, quantity_received) "
        "VALUES (1, 'Laptop', 8), (1, 'Mouse', 5)"  # only 8 of 10 laptops delivered
    ))
    session.execute(text(
        "INSERT INTO invoices (id, invoice_number, vendor_id, po_number, invoice_date, tax, total, source_file) "
        "VALUES (1, 'INV-OLD', 1, 'PO-1001', '2026-08-10', 90, 590, 'previously_processed')"
    ))
    # Explicit ids leave each sequence behind, so move it past the seeded rows.
    # Otherwise the next insert the app makes would collide with id 1.
    for table in TABLES:
        session.execute(text(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)"
        ))


def _reset_database():
    """Empty the test branch, then load the seed data."""
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    with TestSession() as session:
        _seed(session)
        session.commit()


@pytest.fixture
def session():
    """A freshly reset and seeded test database, plus one session for the test."""
    _reset_database()
    s = TestSession()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def make_invoice():
    def _make(**overrides):
        inv = {
            "invoice_number": "INV-NEW", "vendor": "Acme Supplies", "po_number": "PO-1001",
            "invoice_date": "2026-08-15",
            "lines": [{"item": "Mouse", "quantity": 5, "unit_price": 500.0}],
            "subtotal": 2500.0, "tax": 450.0, "total": 2950.0,
        }
        inv.update(overrides)
        return inv
    return _make


@pytest.fixture(autouse=True)
def no_api_pacing(monkeypatch):
    """Tests use fake LLM clients, so skip the real-API wait between calls."""
    import extract
    monkeypatch.setattr(extract, "MIN_SECONDS_BETWEEN_CALLS", 0)