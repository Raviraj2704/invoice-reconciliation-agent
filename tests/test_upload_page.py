"""Tests for the upload page."""
import io

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


@pytest.fixture
def sample_pdf():
    """Create a minimal valid invoice PDF in memory."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, 750, "Test Vendor")
    c.drawString(500, 750, "INVOICE")
    c.setFont("Helvetica", 11)
    c.drawString(50, 700, "Invoice No: TST-001")
    c.drawString(50, 680, "PO Number: PO-1001")
    c.drawString(50, 660, "Date: 2026-09-10")
    c.drawString(50, 600, "Mouse")
    c.drawRightString(300, 600, "10")
    c.drawRightString(400, 600, "Rs. 500.0")
    c.drawRightString(500, 600, "Rs. 5000.0")
    c.drawString(50, 500, "Subtotal")
    c.drawRightString(500, 500, "Rs. 5000.0")
    c.drawString(50, 480, "GST (18%)")
    c.drawRightString(500, 480, "Rs. 900.0")
    c.drawString(50, 460, "Total")
    c.drawRightString(500, 460, "Rs. 5900.0")
    c.save()
    buf.seek(0)
    return buf


def fake_extract(client, text):
    """Stands in for the LLM: returns a fixed invoice, so no Groq calls are made."""
    from extract import InvoiceData
    inv = InvoiceData(
        invoice_number="TST-001",
        vendor="Acme Supplies",
        po_number="PO-1001",
        invoice_date="2026-09-10",
        lines=[{"item": "Mouse", "quantity": 10, "unit_price": 500.0}],
        subtotal=5000.0,
        tax=900.0,
        total=5900.0,
    )
    return inv, 1


@pytest.fixture
def upload_as_reviewer(signed_in, monkeypatch):
    # review_app imports extract_invoice inside the upload handler, so patching the source module works.
    monkeypatch.setattr("extract.extract_invoice", fake_extract)
    return signed_in


def test_upload_page_loads(signed_in):
    r = signed_in("reviewer.one").get("/upload-page")
    assert r.status_code == 200
    assert "Drop a PDF here" in r.text


def test_upload_pdf_shows_decision(upload_as_reviewer, sample_pdf):
    r = upload_as_reviewer("reviewer.one").post(
        "/upload", files={"file": ("invoice.pdf", sample_pdf, "application/pdf")},
    )
    assert r.status_code == 200
    assert "Upload Error" not in r.text
    assert "TST-001" in r.text
    assert "Agent assessment" in r.text


def test_upload_non_pdf_is_rejected(signed_in):
    r = signed_in("reviewer.one").post(
        "/upload", files={"file": ("data.txt", io.BytesIO(b"not a pdf"), "text/plain")},
    )
    assert r.status_code == 400
    assert "PDF file only" in r.text


def test_upload_requires_sign_in(anon_client, sample_pdf):
    r = anon_client.post("/upload", files={"file": ("invoice.pdf", sample_pdf, "application/pdf")},
                         follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_uploader_is_recorded_and_cannot_decide_the_invoice(upload_as_reviewer, sample_pdf, query):
    one = upload_as_reviewer("reviewer.one")
    one.post("/upload", files={"file": ("invoice.pdf", sample_pdf, "application/pdf")})

    uploader = query("SELECT uploaded_by_user_id FROM invoices WHERE invoice_number = 'TST-001'")
    assert uploader[0] == 1

    decision = query("SELECT id FROM decisions WHERE decided_by = 'pending_human' ORDER BY id DESC LIMIT 1")
    r = one.post(f"/decide/{decision[0]}", data={"action": "approve"}, follow_redirects=False)
    assert r.status_code == 403