"""Outils MCP d'administration : modération, finance, offres, blog, système. Rien ne se passe sans confirm=true."""
import json

import pytest

from afrodate.db import ex, q1, val
from afrodate.services import wallet
from test_extras import _key, rpc
from test_mcp_new import call

FULL = "read,write,admin:write"


@pytest.fixture(autouse=True)
def _schema(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def test_every_read_tool_without_argument_answers(app, client, make_user):
    make_user("lecture@t.io", "Awa")
    k = _key(app, FULL)
    from afrodate.blueprints.api import TOOLS
    for name, (_d, schema, _f, scope, _s) in TOOLS.items():
        if scope == "read" and not schema["required"]:
            res, out = call(client, k, name)
            assert not res.get("isError"), (name, out)
            assert "lecture@t.io" not in json.dumps(out), name


def test_nothing_without_confirm_nor_without_scope(app, client, make_user):
    _c, uid = make_user("a@t.io", "Awa")
    full, read = _key(app, FULL), _key(app, "read")
    for name, args in (("grant_promo_coins", {"user_id": uid, "coins": 50}), ("set_coin_pack", {"coins": 10, "price_xaf": 500}), ("upsert_promo_code", {"code": "NOEL", "coins": 5}),
                       ("decide_report", {"report_id": 1, "decision": "suspend"}), ("reject_withdrawal", {"withdrawal_id": 1, "reason": "x"}), ("mark_payment_refunded", {"payment_id": 1}), ("run_jobs", {})):
        assert call(client, full, name, args)[1]["confirmation_required"] is True
        assert "Permission" in call(client, read, name, dict(args, confirm=True))[1]
    with app.app_context():
        assert wallet.balance(uid, "coins_promo") == val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND bucket='coins_promo' AND ref_type!='admin'", (uid,))


def test_moderation(app, client, make_user):
    _c, bad = make_user("bad@t.io", "Bad")
    _c, good = make_user("good@t.io", "Good")
    k = _key(app, FULL)
    with app.app_context():
        mid = ex("INSERT INTO messages(sender_id,recipient_id,body,created_at) VALUES(?,?,'envoie 50000','2026-01-01')", (bad, good))
        ex("INSERT INTO messages(sender_id,recipient_id,body,created_at) VALUES(?,?,'secret prive','2026-01-01')", (good, bad))
        rid = ex("INSERT INTO reports(reporter_id,target_type,target_id,reason,created_at) VALUES(?,'message',?,'arnaque','2026-01-01')", (good, mid))
        pid = ex("INSERT INTO posts(user_id,body,status,created_at) VALUES(?,'bonjour','pending','2026-01-01')", (good,))
    out = call(client, k, "moderation_queue")[1]
    assert out["reports"][0]["content"] == "envoie 50000" and "secret prive" not in json.dumps(out) and out["posts"][0]["post_id"] == pid
    assert call(client, k, "decide_report", {"report_id": rid, "decision": "suspend", "confirm": True})[1]["member_id"] == bad
    assert call(client, k, "decide_report", {"report_id": rid, "decision": "dismiss", "confirm": True})[0]["isError"]
    assert call(client, k, "decide_post", {"post_id": pid, "decision": "approve", "confirm": True})[1]["ok"]
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (bad,))["status"] == "suspended" and q1("SELECT status FROM posts WHERE id=?", (pid,))["status"] == "ok"
        aid = ex("INSERT INTO appeals(user_id,text,created_at) VALUES(?,'erreur','2026-01-01')", (bad,))
    assert call(client, k, "decide_appeal", {"appeal_id": aid, "decision": "accept", "confirm": True})[1]["ok"]
    assert call(client, k, "get_member", {"user_id": bad})[1]["status"] == "active"


def test_money_and_offers(app, client, make_user):
    _c, uid = make_user("m@t.io", "Moussa")
    k = _key(app, FULL)
    before = call(client, k, "get_member", {"user_id": uid})[1]["wallet"]
    assert call(client, k, "grant_promo_coins", {"user_id": uid, "coins": 30, "confirm": True})[1]["promo_balance"] == before["coins_promo"] + 30
    assert call(client, k, "grant_promo_coins", {"user_id": uid, "coins": 999999, "confirm": True})[0]["isError"]
    with app.app_context():
        wallet.credit(uid, "cash_blocked", 5000, "test", 1, "t1")
        wid = ex("INSERT INTO withdrawals(user_id,gross_xaf,commission_xaf,net_xaf,status,created_at) VALUES(?,5000,500,4500,'pending','2026-01-01')", (uid,))
    assert call(client, k, "reject_withdrawal", {"withdrawal_id": wid, "reason": "numéro faux", "confirm": True})[1]["returned_to_member_xaf"] == 5000
    assert call(client, k, "reject_withdrawal", {"withdrawal_id": wid, "reason": "numéro faux", "confirm": True})[0]["isError"]
    after = call(client, k, "get_member", {"user_id": uid})[1]["wallet"]
    assert (after["cash_blocked"], after["cash_available"]) == (0, before["cash_available"] + 5000)
    packs = call(client, k, "set_coin_pack", {"coins": 77, "price_xaf": 500, "confirm": True})[1]
    pack = next(p for p in packs if p["coins"] == 77)
    assert next(p for p in call(client, k, "set_coin_pack", {"pack_id": pack["id"], "active": False, "confirm": True})[1] if p["id"] == pack["id"])["active"] == 0
    assert call(client, k, "upsert_promo_code", {"code": "noel27", "coins": 20, "expires_at": "2027-01-31", "confirm": True})[1]["code"] == "NOEL27"
    assert call(client, k, "upsert_promo_code", {"code": "NOEL27", "active": False, "confirm": True})[1] | {"uses": 0} == {"code": "NOEL27", "coins": 20, "max_uses": 100, "uses": 0, "expires_at": "2027-01-31", "active": 0}
    assert call(client, k, "upsert_promo_code", {"code": "X", "coins": 20, "confirm": True})[0]["isError"]


def test_blog_and_system(app, client):
    k = _key(app, FULL)
    call(client, k, "create_blog_post", {"slug": "essai", "title": "Essai", "body": "Texte"})
    assert call(client, k, "publish_blog_post", {"slug": "essai"})[1]["published"] is True and call(client, k, "get_blog_post", {"slug": "essai"})[1]["published"] == 1
    assert call(client, k, "delete_blog_post", {"slug": "essai", "confirm": True})[1]["deleted"] == "essai" and call(client, k, "get_blog_post", {"slug": "essai"})[0]["isError"]
    assert call(client, k, "create_backup")[1]["file"] in call(client, k, "system_status")[1]["backups"]
    assert call(client, k, "run_jobs", {"confirm": True})[1]["ok"] and any(r["action"] == "mcp.run_jobs" for r in call(client, k, "audit_log")[1])
