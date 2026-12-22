"""Sign-in, session and separation-of-duties rules for Ledger Gate."""
from sqlalchemy import text

import auth


def test_admin_cannot_approve_and_sees_no_decision_buttons(signed_in, pending_id, query):
    admin = signed_in("admin.ops")
    page = admin.get(f"/review/{pending_id}")
    assert page.status_code == 200
    assert "name='action'" not in page.text
    assert "cannot approve or reject" in page.text

    r = admin.post(f"/decide/{pending_id}", data={"action": "approve"}, follow_redirects=False)
    assert r.status_code == 403
    assert query("SELECT decided_by FROM decisions WHERE id = :id", id=pending_id)[0] == "pending_human"


def test_uploader_cannot_decide_their_own_invoice(signed_in, session, pending_id, query):
    session.execute(text(
        "UPDATE invoices SET uploaded_by_user_id = 1 "
        "WHERE id = (SELECT invoice_id FROM decisions WHERE id = :d)"
    ), {"d": pending_id})
    session.commit()

    one = signed_in("reviewer.one")
    assert one.post(f"/decide/{pending_id}", data={"action": "approve"}, follow_redirects=False).status_code == 403

    two = signed_in("reviewer.two")
    assert two.post(f"/decide/{pending_id}", data={"action": "approve"}, follow_redirects=False).status_code == 303
    row = query("SELECT outcome, decided_by_user_id FROM decisions WHERE id = :id", id=pending_id)
    assert tuple(row) == ("approve", 2)


def test_decision_is_attributed_in_the_audit_log(signed_in, pending_id, query):
    signed_in("reviewer.two").post(f"/decide/{pending_id}", data={"action": "reject"}, follow_redirects=False)
    row = query("SELECT actor_user_id FROM audit_log WHERE step = 'human_decision' ORDER BY id DESC LIMIT 1")
    assert row[0] == 2


def test_wrong_password_and_unknown_user_look_the_same(anon_client):
    a = anon_client.post("/login", data={"username": "reviewer.one", "password": "wrong-password-value"})
    b = anon_client.post("/login", data={"username": "nobody", "password": "wrong-password-value"})
    assert a.status_code == b.status_code == 401
    assert "Invalid username or password." in a.text and "Invalid username or password." in b.text


def test_signed_in_user_is_sent_away_from_the_login_page(signed_in):
    r = signed_in("reviewer.one").get("/login", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_tampered_cookie_is_rejected(signed_in):
    c = signed_in("reviewer.one")
    c.cookies.set(auth.SESSION_COOKIE, "1.9999999999.deadbeef")
    assert c.get("/", follow_redirects=False).status_code == 303


def test_logout_ends_the_session(signed_in):
    c = signed_in("reviewer.one")
    assert c.post("/logout", follow_redirects=False).status_code == 303
    assert c.get("/", follow_redirects=False).status_code == 303


def test_deactivated_user_loses_access_at_once(signed_in, session):
    c = signed_in("reviewer.two")
    session.execute(text("UPDATE users SET is_active = false WHERE username = 'reviewer.two'"))
    session.commit()
    assert c.get("/", follow_redirects=False).status_code == 303


def test_login_page_sets_security_headers(anon_client):
    r = anon_client.get("/login")
    assert r.status_code == 200
    assert r.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_session_token_expires_after_the_window():
    token = auth.make_token(1, now=1_000)
    assert auth.read_token(token, now=1_000 + 60) == 1
    assert auth.read_token(token, now=1_000 + auth.SESSION_MAX_AGE + 1) is None


def test_session_token_signed_with_another_secret_is_rejected(monkeypatch):
    token = auth.make_token(1, now=1_000)
    monkeypatch.setattr(auth, "SECRET", b"a-different-secret-entirely")
    assert auth.read_token(token, now=1_000) is None


def test_garbage_tokens_are_rejected():
    for junk in (None, "", "garbage", "1.2", "x.y.z", "1.2.3.4"):
        assert auth.read_token(junk) is None