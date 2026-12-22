"""Ledger Gate: sign-in and the review screen for invoices the agent could not decide alone.

Run:   python review_app.py        then open http://127.0.0.1:8000/login
Accounts are created with create_user.py. There is no public sign-up.

Rules, enforced in code and again in the database:
  - Only reviewers can approve or reject. Admins manage accounts and cannot decide.
  - The person who uploaded an invoice cannot decide it.
  - A decision is final. The update succeeds only while the invoice is still pending.

All invoice text comes from untrusted PDFs, so it is HTML-escaped on every page.
"""
import html
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from auth import (ROLE_ADMIN, ROLE_REVIEWER, SESSION_COOKIE, SESSION_MAX_AGE,
                  authenticate, load_user, make_token, read_token)
from db import get_session
from extract import ROOT
from vendor_email import draft_vendor_email

load_dotenv(ROOT / ".env")

BRAND = "Ledger Gate"
SECURE_COOKIES = os.getenv("APP_ENV") == "production"  # HTTPS only in production
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

BRAND_MARK = (
    "<svg class='mark' viewBox='0 0 24 24' aria-hidden='true'>"
    "<rect x='2' y='2' width='20' height='20' rx='6'/>"
    "<path d='M7.5 12.5l3 3L16.5 9'/></svg>"
)

CSS = """
:root{--bg:#f5f4f0;--surface:#fff;--ink:#0f1b2d;--muted:#667085;--line:#e4e2dc;--brand:#0f766e;
--brand-ink:#0b5f58;--navy:#13294b;--ok-bg:#dcfce7;--ok:#166534;--warn-bg:#fef3c7;--warn:#92400e;
--bad-bg:#fee2e2;--bad:#991b1b;--radius:14px;
--shadow:0 1px 2px rgba(15,27,45,.04),0 8px 24px -12px rgba(15,27,45,.12)}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--brand-ink);text-decoration:none}a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px;border-radius:6px}
h1{font-size:24px;letter-spacing:-.01em;margin:0 0 6px}
h2{font-size:15px;margin:0 0 12px}
.muted{color:var(--muted)}
.fine{color:var(--muted);font-size:12px;margin:10px 0 0}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 56px}
.topbar{position:sticky;top:0;z-index:5;display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;padding:12px 20px;background:rgba(255,255,255,.9);backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;font-weight:600;letter-spacing:-.01em;color:var(--ink)}
.brand:hover{text-decoration:none}
.mark{width:26px;height:26px;flex:none}
.mark rect{fill:var(--brand)}
.mark path{fill:none;stroke:#fff;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
.nav{display:flex;align-items:center;gap:4px}
.nav a{padding:6px 10px;border-radius:8px;color:var(--muted);font-weight:500}
.nav a:hover{color:var(--ink);background:#eeede8;text-decoration:none}
.who{display:flex;align-items:center;gap:10px;color:var(--muted)}
.who form{margin:0}
.role{font-size:11px;padding:2px 8px;border-radius:999px;background:#eeede8;color:var(--ink);text-transform:capitalize}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px 20px;margin:0 0 16px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;box-shadow:var(--shadow)}
.stat b{display:block;font-size:22px;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.stat span{color:var(--muted);font-size:12px}
.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);background:var(--surface)}
table{width:100%;border-collapse:collapse}
th,td{padding:11px 14px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);background:#faf9f6;font-weight:600}
tr:last-child td{border-bottom:0}
.num{text-align:right;font-variant-numeric:tabular-nums}
.badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:500;background:#eeede8}
.b-approve{background:var(--ok-bg);color:var(--ok)}
.b-review{background:var(--warn-bg);color:var(--warn)}
.b-reject{background:var(--bad-bg);color:var(--bad)}
.flag{display:inline-block;background:var(--warn-bg);color:var(--warn);border-radius:6px;padding:1px 7px;margin:0 4px 4px 0;font-size:12px}
.grid{display:grid;grid-template-columns:1.6fr 1fr;gap:16px;align-items:start}
@media(max-width:820px){.grid{grid-template-columns:1fr}}
.kv{display:grid;grid-template-columns:110px 1fr;gap:8px 12px;margin:0}
.kv dt{color:var(--muted)}
.kv dd{margin:0}
label{display:block;font-weight:500;margin:0 0 12px}
input,textarea{display:block;width:100%;margin-top:6px;padding:10px 12px;border:1px solid #d6d3cb;border-radius:10px;background:#fff;font:inherit;color:var(--ink)}
input:focus,textarea:focus{outline:2px solid var(--brand);outline-offset:0;border-color:transparent}
.btn{display:inline-flex;align-items:center;justify-content:center;height:40px;padding:0 16px;border-radius:10px;border:1px solid transparent;font:inherit;font-weight:500;font-size:14px;cursor:pointer;transition:background .15s,transform .05s}
.btn:active{transform:translateY(1px)}
.primary{background:var(--navy);color:#fff}
.primary:hover{background:#0c1f38}
.approve{background:var(--brand);color:#fff}
.approve:hover{background:var(--brand-ink)}
.reject{background:#fff;color:var(--bad);border-color:#f3c4c4}
.reject:hover{background:var(--bad-bg)}
.ghost{background:transparent;color:var(--muted);border-color:var(--line)}
.ghost:hover{color:var(--ink);background:#f1f0ec}
.wide{width:100%}
.actions{display:flex;gap:10px;flex-wrap:wrap}
.alert{background:var(--bad-bg);color:var(--bad);border-radius:10px;padding:10px 12px;margin:0 0 14px;font-size:13px}
.notice{background:#eef6f5;color:#0b4f4a;border-radius:10px;padding:10px 12px;margin:0 0 16px;font-size:13px}
.empty{padding:28px;text-align:center;color:var(--muted)}
.auth{min-height:100vh;display:grid;place-items:center;padding:24px}
.auth-card{width:min(400px,100%);background:#fff;border:1px solid var(--line);border-radius:18px;box-shadow:0 18px 40px -22px rgba(15,27,45,.28);padding:32px}
.auth-brand{display:flex;align-items:center;gap:10px;font-weight:600;margin-bottom:22px}
.dropzone{border:1.5px dashed #b9c8c5;border-radius:var(--radius);padding:40px 24px;text-align:center;background:#f7fbfa;cursor:pointer;transition:background .15s,border-color .15s}
.dropzone:hover,.dropzone.is-over{background:#eef6f5;border-color:var(--brand)}
pre{white-space:pre-wrap;background:#faf9f6;border:1px solid var(--line);padding:12px;border-radius:10px;font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
"""

UPLOAD_JS = """
(function () {
  var zone = document.getElementById('drop-zone');
  var input = document.getElementById('file-input');
  var form = document.getElementById('upload-form');
  if (!zone || !input || !form) return;
  zone.addEventListener('click', function () { input.click(); });
  zone.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); }
  });
  input.addEventListener('change', function () { if (input.files.length) form.submit(); });
  ['dragenter', 'dragover'].forEach(function (t) {
    zone.addEventListener(t, function (e) { e.preventDefault(); zone.classList.add('is-over'); });
  });
  ['dragleave', 'drop'].forEach(function (t) {
    zone.addEventListener(t, function () { zone.classList.remove('is-over'); });
  });
  zone.addEventListener('drop', function (e) {
    e.preventDefault();
    if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; form.submit(); }
  });
})();
"""

DECISION_SQL = """
SELECT d.id, d.outcome, d.flags, d.explanation, d.decided_by, d.decided_by_user_id,
       i.id AS invoice_id, i.invoice_number, i.po_number, i.invoice_date, i.tax, i.total,
       i.uploaded_by_user_id, up.full_name AS uploaded_by,
       v.name AS vendor, v.email AS vendor_email
FROM decisions d
JOIN invoices i ON i.id = d.invoice_id
LEFT JOIN vendors v ON v.id = i.vendor_id
LEFT JOIN users up ON up.id = i.uploaded_by_user_id
"""

STATUS_LABELS = {"approve": "Approved", "review": "Needs review", "reject": "Rejected"}

app = FastAPI(title=BRAND)


class LoginRequired(Exception):
    """Raised when a page needs a signed-in user and there isn't one."""


def esc(x):
    return html.escape("" if x is None else str(x))


def money(x):
    return "-" if x is None else f"Rs. {x:,.2f}"


def flag_tags(flags):
    return "".join(f"<span class='flag'>{esc(f)}</span>" for f in (flags or "").split(",") if f)


def status_badge(outcome):
    return f"<span class='badge b-{esc(outcome)}'>{esc(STATUS_LABELS.get(outcome, outcome))}</span>"


def check_origin(request: Request):
    """Block cross-site posts: browsers send Origin on POST and it must match this host."""
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Cross-site request blocked")


def get_client():
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    from groq import Groq
    return Groq(api_key=key)


def page(title, body, user=None, status=200):
    header = ""
    if user:
        header = (
            "<header class='topbar'>"
            f"<a class='brand' href='/'>{BRAND_MARK}<span>{BRAND}</span></a>"
            "<nav class='nav'><a href='/'>Awaiting review</a><a href='/upload-page'>Upload</a></nav>"
            "<div class='who'>"
            f"<span>{esc(user['full_name'])}</span><span class='role'>{esc(user['role'])}</span>"
            "<form method='post' action='/logout'>"
            "<button class='btn ghost' type='submit'>Sign out</button></form>"
            "</div></header>"
        )
    document = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<link rel='icon' href='data:,'>"
        f"<title>{esc(title)} · {BRAND}</title>"
        f"<style>{CSS}</style></head><body>{header}{body}</body></html>"
    )
    return HTMLResponse(document, status_code=status)


def error_page(heading, message, user=None, status=400):
    body = (
        "<div class='wrap'><div class='card'>"
        f"<h2>{esc(heading)}</h2><p>{esc(message)}</p>"
        "<a href='/upload-page'>Try another file</a></div></div>"
    )
    return page(heading, body, user=user, status=status)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
    )
    if SECURE_COOKIES:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.exception_handler(LoginRequired)
def _send_to_login(request: Request, exc: LoginRequired):
    return RedirectResponse("/login", status_code=303)


def _user_from_request(request, session):
    user_id = read_token(request.cookies.get(SESSION_COOKIE))
    return load_user(session, user_id) if user_id is not None else None


def current_user(request: Request, session: Session = Depends(get_session)):
    user = _user_from_request(request, session)
    if user is None:
        raise LoginRequired()
    return user


def login_page(username="", error=None, status=200):
    alert = f"<div class='alert' role='alert'>{esc(error)}</div>" if error else ""
    body = (
        "<main class='auth'><div class='auth-card'>"
        f"<div class='auth-brand'>{BRAND_MARK}<span>{BRAND}</span></div>"
        "<h1>Sign in</h1>"
        "<p class='muted'>Invoice approvals for your finance team.</p>"
        f"{alert}"
        "<form method='post' action='/login'>"
        "<label>Username"
        f"<input name='username' value='{esc(username)}' autocomplete='username' required autofocus>"
        "</label>"
        "<label>Password"
        "<input name='password' type='password' autocomplete='current-password' required>"
        "</label>"
        "<button class='btn primary wide' type='submit'>Sign in</button>"
        "</form>"
        "<p class='fine'>Accounts are created by your administrator.</p>"
        "</div></main>"
    )
    return page("Sign in", body, status=status)


# ---------- sign-in ----------

@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request, session: Session = Depends(get_session)):
    if _user_from_request(request, session) is not None:
        return RedirectResponse("/", status_code=303)
    return login_page()


@app.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, username: str = Form(""), password: str = Form(""),
                 session: Session = Depends(get_session)):
    check_origin(request)
    user = authenticate(session, username, password)
    if user is None:
        return login_page(username=username, error="Invalid username or password.", status=401)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        SESSION_COOKIE, make_token(user["id"]), max_age=SESSION_MAX_AGE,
        httponly=True, samesite="lax", secure=SECURE_COOKIES, path="/",
    )
    return response


@app.post("/logout")
def logout(request: Request):
    check_origin(request)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=SECURE_COOKIES)
    return response


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/static/upload.js")
def upload_js():
    return Response(UPLOAD_JS, media_type="application/javascript")


# ---------- queue ----------

def queue_row(d):
    return (
        f"<tr><td><a href='/review/{d['id']}'>{esc(d['invoice_number'])}</a></td>"
        f"<td>{esc(d['vendor'])}</td>"
        f"<td class='num'>{money(d['total'])}</td>"
        f"<td>{flag_tags(d['flags'])}</td>"
        f"<td>{esc(d['uploaded_by'] or 'Batch agent')}</td></tr>"
    )


@app.get("/", response_class=HTMLResponse)
def queue(user: dict = Depends(current_user), session: Session = Depends(get_session)):
    pending = session.execute(
        text(DECISION_SQL + " WHERE d.decided_by = 'pending_human' ORDER BY d.id")
    ).mappings().all()
    stats = session.execute(text(
        "SELECT COUNT(*) FILTER (WHERE decided_by_user_id IS NULL AND outcome = 'approve') AS auto_ok, "
        "COUNT(*) FILTER (WHERE decided_by_user_id IS NULL AND outcome = 'reject') AS auto_reject, "
        "COUNT(*) FILTER (WHERE decided_by_user_id IS NOT NULL) AS by_people "
        "FROM decisions"
    )).mappings().one()

    notice = ""
    if user["role"] == ROLE_ADMIN:
        notice = "<div class='notice'>Admins can view the queue but cannot approve or reject invoices.</div>"
    rows = "".join(queue_row(d) for d in pending) or (
        "<tr><td colspan='5' class='empty'>No invoices are waiting for review.</td></tr>"
    )
    body = (
        "<div class='wrap'>"
        "<h1>Awaiting review</h1>"
        "<p class='muted'>Invoices the agent could not settle on its own.</p>"
        f"{notice}"
        "<div class='stats'>"
        f"<div class='stat'><b>{len(pending)}</b><span>Waiting for review</span></div>"
        f"<div class='stat'><b>{stats['auto_ok']}</b><span>Auto-approved</span></div>"
        f"<div class='stat'><b>{stats['auto_reject']}</b><span>Auto-rejected</span></div>"
        f"<div class='stat'><b>{stats['by_people']}</b><span>Decided by reviewers</span></div>"
        "</div>"
        "<div class='table-wrap'><table>"
        "<thead><tr><th>Invoice</th><th>Vendor</th><th class='num'>Total</th>"
        "<th>Flags</th><th>Uploaded by</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
        "</div>"
    )
    return page("Awaiting review", body, user=user)


# ---------- upload ----------

@app.get("/upload-page", response_class=HTMLResponse)
def upload_page_view(user: dict = Depends(current_user)):
    body = (
        "<div class='wrap' style='max-width:680px'>"
        "<h1>Upload invoice</h1>"
        "<p class='muted'>The agent reads the PDF, checks it against the purchase order and "
        "delivery receipts, and sends anything it cannot settle to review.</p>"
        "<form id='upload-form' class='card' method='post' action='/upload' enctype='multipart/form-data'>"
        "<div id='drop-zone' class='dropzone' role='button' tabindex='0' aria-label='Choose an invoice PDF'>"
        "<p><b>Drop a PDF here</b> or click to choose a file</p>"
        "<p class='fine'>Text-based PDF only, up to 10 MB</p>"
        "<input id='file-input' type='file' name='file' accept='application/pdf,.pdf' hidden>"
        "</div>"
        "</form>"
        "<p class='fine'>You can upload invoices, but you cannot decide the ones you uploaded.</p>"
        "<script src='/static/upload.js' defer></script>"
        "</div>"
    )
    return page("Upload invoice", body, user=user)


def _attribute_upload(session, decision_id, user_id):
    """Record who uploaded the invoice behind a decision, and who the audit entry belongs to."""
    invoice_id = session.execute(
        text("SELECT invoice_id FROM decisions WHERE id = :d"), {"d": decision_id}
    ).scalar_one()
    session.execute(
        text("UPDATE invoices SET uploaded_by_user_id = COALESCE(uploaded_by_user_id, :u) WHERE id = :i"),
        {"u": user_id, "i": invoice_id},
    )
    session.execute(
        text("UPDATE audit_log SET actor_user_id = :u WHERE id = "
             "(SELECT MAX(id) FROM audit_log WHERE invoice_id = :i AND step = 'decide')"),
        {"u": user_id, "i": invoice_id},
    )
    session.commit()


@app.post("/upload", response_class=HTMLResponse)
async def upload_invoice(request: Request, file: UploadFile = File(...),
                         user: dict = Depends(current_user), session: Session = Depends(get_session)):
    check_origin(request)
    if not (file.filename or "").lower().endswith(".pdf"):
        return error_page("Upload Error", "Upload a PDF file only.", user)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return error_page("Upload Error", "The file is larger than 10 MB.", user)
    if not data.startswith(b"%PDF"):
        return error_page("Upload Error", "This file is not a valid PDF.", user)

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(data)
            tmp_path = tmp.name

        from pypdf import PdfReader
        from agent import record
        from extract import extract_invoice
        from matcher import match_invoice

        client = get_client()
        reader = PdfReader(tmp_path)
        pages = [t.strip() for t in ((p.extract_text() or "") for p in reader.pages) if t.strip()]
        if not pages:
            raise ValueError("No readable text found in PDF.")

        results = []
        for idx, page_text in enumerate(pages, start=1):
            source_name = f"{file.filename}#p{idx}" if len(pages) > 1 else file.filename
            try:
                inv, _ = extract_invoice(client, page_text)
                inv_dict = inv.model_dump(mode="json")
                match_result = match_invoice(session, inv_dict)
                outcome = match_result["outcome"]
                decided_by = "pending_human" if outcome == "review" else "agent"
                state = {"pdf": source_name, "invoice": inv_dict,
                         "flags": match_result["flags"], "explanation": match_result["explanation"]}
                decision_id = record(session, state, outcome, decided_by)
                results.append({"decision_id": decision_id, "inv": inv_dict, "outcome": outcome,
                                "flags": match_result["flags"], "explanation": match_result["explanation"]})
            except Exception as page_err:
                state = {"pdf": source_name, "invoice": None, "flags": ["extraction_failed"],
                         "explanation": f"Could not extract page {idx}: {page_err}"}
                decision_id = record(session, state, "review", "pending_human")
                results.append({
                    "decision_id": decision_id,
                    "inv": {"invoice_number": f"Page {idx}", "vendor": "-", "po_number": "-", "total": None},
                    "outcome": "review", "flags": ["extraction_failed"], "explanation": state["explanation"],
                })
            _attribute_upload(session, decision_id, user["id"])

        if len(results) == 1:
            r = results[0]
            inv_dict = r["inv"]
            vrow = session.execute(
                text("SELECT email FROM vendors WHERE name = :name"), {"name": inv_dict["vendor"]}
            ).mappings().first()
            email_draft = draft_vendor_email(
                client, inv_dict["vendor"], vrow["email"] if vrow else "",
                inv_dict["invoice_number"], inv_dict["po_number"], r["explanation"],
            )
            body = (
                "<div class='wrap'>"
                "<a class='muted' href='/'>&larr; Back to queue</a>"
                f"<div style='display:flex;align-items:center;gap:12px;margin:10px 0 18px'>"
                f"<h1 style='margin:0'>Invoice {esc(inv_dict['invoice_number'])}</h1>"
                f"{status_badge(r['outcome'])}</div>"
                "<div class='grid'><div>"
                "<div class='card'><h2>Invoice details</h2><dl class='kv'>"
                f"<dt>Vendor</dt><dd>{esc(inv_dict['vendor'])}</dd>"
                f"<dt>PO</dt><dd>{esc(inv_dict['po_number'])}</dd>"
                f"<dt>Total</dt><dd><b>{money(inv_dict['total'])}</b></dd>"
                "</dl></div></div><div>"
                "<div class='card'><h2>Agent assessment</h2>"
                f"<p>{flag_tags(','.join(r['flags']))}</p>"
                f"<p class='muted' style='margin:0'>{esc(r['explanation'])}</p></div>"
                "<div class='card'><h2>Vendor email draft</h2>"
                f"<p class='muted' style='margin:0 0 8px'>To: {esc(email_draft.get('to', 'not provided'))}</p>"
                f"<p style='margin:0 0 10px'>Subject: <b>{esc(email_draft.get('subject'))}</b></p>"
                f"<pre>{esc(email_draft.get('body'))}</pre>"
                f"<p class='fine'>Draft only. Check it, then send it from your own email app. "
                f"Written by: {esc(email_draft.get('source'))}.</p></div>"
                "</div></div></div>"
            )
            return page(f"Invoice {inv_dict['invoice_number']}", body, user=user)

        approved = sum(1 for r in results if r["outcome"] == "approve")
        rejected = sum(1 for r in results if r["outcome"] == "reject")
        waiting = sum(1 for r in results if r["outcome"] == "review")
        table_rows = "".join(
            f"<tr><td><a href='/review/{r['decision_id']}'>{esc(r['inv']['invoice_number'])}</a></td>"
            f"<td>{esc(r['inv']['vendor'])}</td>"
            f"<td class='num'>{money(r['inv']['total'])}</td>"
            f"<td>{status_badge(r['outcome'])}</td>"
            f"<td>{flag_tags(','.join(r['flags']))}</td></tr>"
            for r in results
        )
        body = (
            "<div class='wrap'>"
            "<a class='muted' href='/'>&larr; Back to queue</a>"
            f"<h1 style='margin-top:10px'>Batch upload complete ({len(results)} invoices)</h1>"
            "<div class='stats'>"
            f"<div class='stat'><b>{approved}</b><span>Auto-approved</span></div>"
            f"<div class='stat'><b>{rejected}</b><span>Auto-rejected</span></div>"
            f"<div class='stat'><b>{waiting}</b><span>Sent to review</span></div>"
            "</div>"
            "<div class='table-wrap'><table>"
            "<thead><tr><th>Invoice</th><th>Vendor</th><th class='num'>Total</th>"
            "<th>Outcome</th><th>Flags</th></tr></thead>"
            f"<tbody>{table_rows}</tbody></table></div></div>"
        )
        return page("Batch upload results", body, user=user)

    except Exception as err:
        return error_page("Upload Error", str(err), user)
    finally:
        if tmp_path and Path(tmp_path).exists():
            Path(tmp_path).unlink()


# ---------- review ----------

def decision_panel(d, user):
    if d["decided_by"] != "pending_human":
        return (
            "<div class='card'><h2>Final decision</h2>"
            f"<p style='margin:0'>{status_badge(d['outcome'])} by {esc(d['decided_by'])}</p></div>"
        )
    if user["role"] == ROLE_ADMIN:
        return "<div class='notice'>Admins can view invoices but cannot approve or reject them.</div>"
    if d["uploaded_by_user_id"] == user["id"]:
        return "<div class='notice'>You uploaded this invoice, so a different reviewer must decide it.</div>"
    return (
        f"<form class='card' method='post' action='/decide/{d['id']}'>"
        "<h2>Your decision</h2>"
        "<label>Note (optional)<textarea name='note' rows='3' maxlength='500'></textarea></label>"
        "<div class='actions'>"
        "<button class='btn approve' type='submit' name='action' value='approve'>Approve</button>"
        "<button class='btn reject' type='submit' name='action' value='reject'>Reject</button>"
        "</div>"
        f"<p class='fine'>Recorded as {esc(user['full_name'])}. Decisions cannot be changed.</p>"
        "</form>"
    )


def draft_card(draft_row):
    if not draft_row:
        return ""
    e = json.loads(draft_row["detail"])
    return (
        "<div class='card'><h2>Vendor email draft</h2>"
        f"<p class='muted' style='margin:0 0 8px'>To: {esc(e.get('to') or 'not provided')}</p>"
        f"<p style='margin:0 0 10px'>Subject: <b>{esc(e.get('subject'))}</b></p>"
        f"<pre>{esc(e.get('body'))}</pre>"
        f"<p class='fine'>Draft only. Written by: {esc(e.get('source'))}.</p></div>"
    )


@app.get("/review/{decision_id}", response_class=HTMLResponse)
def review(decision_id: int, user: dict = Depends(current_user), session: Session = Depends(get_session)):
    d = session.execute(text(DECISION_SQL + " WHERE d.id = :id"), {"id": decision_id}).mappings().first()
    if d is None:
        raise HTTPException(404, "Decision not found")
    lines = session.execute(
        text("SELECT item, quantity, unit_price FROM invoice_lines WHERE invoice_id = :invoice_id"),
        {"invoice_id": d["invoice_id"]},
    ).mappings().all()
    draft_row = session.execute(
        text("SELECT detail FROM audit_log WHERE invoice_id = :invoice_id AND step = 'email_draft' "
             "ORDER BY id DESC LIMIT 1"),
        {"invoice_id": d["invoice_id"]},
    ).mappings().first()

    line_rows = "".join(
        f"<tr><td>{esc(l['item'])}</td><td class='num'>{l['quantity']}</td>"
        f"<td class='num'>{money(l['unit_price'])}</td>"
        f"<td class='num'>{money(l['quantity'] * l['unit_price'])}</td></tr>"
        for l in lines
    ) or "<tr><td colspan='4' class='empty'>No line items.</td></tr>"

    draft_button = ""
    if d["decided_by"] == "pending_human" and user["role"] == ROLE_REVIEWER:
        draft_button = (
            f"<form method='post' action='/draft/{d['id']}' style='margin-bottom:16px'>"
            "<button class='btn ghost' type='submit'>Draft vendor email</button></form>"
        )

    body = (
        "<div class='wrap'>"
        "<a class='muted' href='/'>&larr; Back to queue</a>"
        f"<div style='display:flex;align-items:center;gap:12px;margin:10px 0 18px'>"
        f"<h1 style='margin:0'>Invoice {esc(d['invoice_number'])}</h1>{status_badge(d['outcome'])}</div>"
        "<div class='grid'><div>"
        "<div class='card'><h2>Invoice details</h2><dl class='kv'>"
        f"<dt>Vendor</dt><dd>{esc(d['vendor'])}</dd>"
        f"<dt>PO</dt><dd>{esc(d['po_number'])}</dd>"
        f"<dt>Date</dt><dd>{esc(d['invoice_date'])}</dd>"
        f"<dt>Uploaded by</dt><dd>{esc(d['uploaded_by'] or 'Batch agent')}</dd>"
        f"<dt>Tax</dt><dd>{money(d['tax'])}</dd>"
        f"<dt>Total</dt><dd><b>{money(d['total'])}</b></dd>"
        "</dl></div>"
        "<div class='table-wrap'><table>"
        "<thead><tr><th>Item</th><th class='num'>Qty</th><th class='num'>Rate</th><th class='num'>Amount</th></tr></thead>"
        f"<tbody>{line_rows}</tbody></table></div>"
        "</div><div>"
        "<div class='card'><h2>Agent assessment</h2>"
        f"<p>{flag_tags(d['flags'])}</p>"
        f"<p class='muted' style='margin:0'>{esc(d['explanation'])}</p></div>"
        f"{draft_button}{draft_card(draft_row)}{decision_panel(d, user)}"
        "</div></div></div>"
    )
    return page(f"Invoice {d['invoice_number']}", body, user=user)


@app.post("/draft/{decision_id}")
def draft(decision_id: int, request: Request, user: dict = Depends(current_user),
          session: Session = Depends(get_session)):
    check_origin(request)
    if user["role"] != ROLE_REVIEWER:
        raise HTTPException(403, "Only reviewers can draft vendor emails.")
    d = session.execute(text(DECISION_SQL + " WHERE d.id = :id"), {"id": decision_id}).mappings().first()
    if d is None:
        raise HTTPException(404, "Decision not found")
    email = draft_vendor_email(
        get_client(), d["vendor"], d["vendor_email"], d["invoice_number"], d["po_number"], d["explanation"],
    )
    session.execute(
        text("INSERT INTO audit_log (invoice_id, step, detail, actor_user_id) "
             "VALUES (:invoice_id, 'email_draft', :detail, :uid)"),
        {"invoice_id": d["invoice_id"], "detail": json.dumps(email), "uid": user["id"]},
    )
    session.commit()
    return RedirectResponse(f"/review/{decision_id}", status_code=303)


@app.post("/decide/{decision_id}")
def decide(decision_id: int, request: Request, action: str = Form(...), note: str = Form(""),
           user: dict = Depends(current_user), session: Session = Depends(get_session)):
    check_origin(request)
    if action not in ("approve", "reject"):
        raise HTTPException(400, "Invalid action")
    if user["role"] != ROLE_REVIEWER:
        raise HTTPException(403, "Admins cannot approve or reject invoices.")
    note = note.strip()[:500]

    d = session.execute(text(DECISION_SQL + " WHERE d.id = :id"), {"id": decision_id}).mappings().first()
    if d is None:
        raise HTTPException(404, "Decision not found")
    if d["decided_by"] != "pending_human":
        raise HTTPException(409, "This invoice has already been decided.")
    if d["uploaded_by_user_id"] == user["id"]:
        raise HTTPException(403, "You uploaded this invoice, so a different reviewer must decide it.")

    explanation = d["explanation"] + (f" | Reviewer note ({user['full_name']}): {note}" if note else "")
    # The database repeats the rules: only a pending decision, never decided by its uploader.
    result = session.execute(text(
        "UPDATE decisions SET outcome = :action, decided_by = :name, decided_by_user_id = :uid, "
        "explanation = :explanation "
        "WHERE id = :id AND decided_by = 'pending_human' AND decided_by_user_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM invoices i "
        "                WHERE i.id = decisions.invoice_id AND i.uploaded_by_user_id = :uid)"
    ), {"action": action, "name": user["full_name"], "uid": user["id"],
        "explanation": explanation, "id": decision_id})
    if result.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "This invoice could not be decided. It may already have a decision.")

    session.execute(
        text("INSERT INTO audit_log (invoice_id, step, detail, actor_user_id) "
             "VALUES (:invoice_id, 'human_decision', :detail, :uid)"),
        {"invoice_id": d["invoice_id"],
         "detail": json.dumps({"agent_outcome": d["outcome"], "human_outcome": action,
                               "reviewer": user["username"]}),
         "uid": user["id"]},
    )
    session.commit()
    return RedirectResponse("/", status_code=303)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)