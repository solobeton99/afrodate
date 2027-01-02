"""Aucun e-mail réel vers les comptes de test ou de démonstration."""
import smtplib

import pytest

from afrodate.services import notify


@pytest.mark.parametrize("to,fake", [
    ("afrodate.qa.20261219.9@example.com", True), ("m5@demo.afrodate.org", True), ("demo@afrodate.org", True), ("Demo-Admin@Afrodate.org ", True), ("a@b.test", True),
    ("contact@afrodate.org", False), ("awa@gmail.com", False), ("x@myexample.com", False), ("x@contest.com", False)])
def test_undeliverable(to, fake):
    assert notify.undeliverable(to) is fake


def test_reminder_skips_fake_and_reaches_real(app, make_user, monkeypatch):
    from afrodate.db import ex, now, q, set_setting
    from afrodate.services import digest
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, m): sent.append(m["To"])
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    ids = [make_user(m)[1] for m in ("afrodate.qa.20261219.9@example.com", "m5@demo.afrodate.org", "vraie@gmail.com")]
    make_user("nouveau@gmail.com")
    with app.app_context():
        set_setting("smtp.host", "smtp.gmail.com")
        for i in ids:
            ex("UPDATE users SET last_seen=?, digest_at=NULL WHERE id=?", (now(delta_days=-20), i))
        digest_run = next(getattr(digest, n) for n in ("run", "send_digests", "run_digest") if hasattr(digest, n))
        digest_run()
        assert sent == ["vraie@gmail.com"]
        assert {r["target"] for r in q("SELECT target FROM outbox WHERE status='skipped'")} == {"afrodate.qa.20261219.9@example.com", "m5@demo.afrodate.org"}
