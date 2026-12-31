import hashlib
import hmac
import json

from afrodate.db import ex, q, q1, val, set_setting
from afrodate.security import sha
from afrodate.services import wallet
from conftest import csrf_of


def _key(app, scopes):
    import secrets
    k = "afd_" + secrets.token_urlsafe(16)
    with app.app_context():
        ex("INSERT INTO api_keys(name,key_hash,scopes,created_at) VALUES('t',?,?,'2026-01-01')", (sha(k), scopes))
    return k


def rpc(c, k, method, params=None):
    return c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers={"Authorization": f"Bearer {k}"})


def test_api_requires_key(app, client):
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
    assert client.get("/api/v1/stats").status_code == 401
    assert client.post("/mcp", json={}).status_code == 401
    assert client.get("/api/v1/stats", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_api_scopes(app, client):
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
    k = _key(app, "read")
    assert client.get("/api/v1/stats", headers={"Authorization": f"Bearer {k}"}).status_code == 200
    assert client.post("/api/v1/gifts/upsert", json={"slug": "x", "name": "X", "price": 5}, headers={"Authorization": f"Bearer {k}"}).status_code == 403


def test_mcp_tools_and_sensitive_confirmation(app, make_user):
    c, uid = make_user("mcp@test.io")
    target_c, tid = make_user("tg@test.io", "Cible")
    k = _key(app, "read,write")
    r = rpc(c, k, "tools/list").get_json()
    names = [t["name"] for t in r["result"]["tools"]]
    assert "get_stats" in names and "suspend_user" in names
    # sensible sans scope admin:write : refusé
    r = rpc(c, k, "tools/call", {"name": "suspend_user", "arguments": {"user_id": tid, "confirm": True}}).get_json()
    assert r["result"]["isError"]
    k2 = _key(app, "admin:write")
    # sans confirm : demande de confirmation, rien n'est exécuté
    r = rpc(c, k2, "tools/call", {"name": "suspend_user", "arguments": {"user_id": tid}}).get_json()
    assert "confirmation_required" in r["result"]["content"][0]["text"]
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (tid,))["status"] == "active"
    rpc(c, k2, "tools/call", {"name": "suspend_user", "arguments": {"user_id": tid, "confirm": True}})
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (tid,))["status"] == "suspended"
        assert q1("SELECT 1 FROM audit_log WHERE action='mcp.suspend_user'")


def test_mcp_cannot_sell_verification_badge(app, make_user):
    c, _ = make_user("mcpb@test.io")
    k = _key(app, "write")
    r = rpc(c, k, "tools/call", {"name": "upsert_badge", "arguments": {"code": "vv", "name": "V", "category": "verification", "price_xaf": 500}}).get_json()
    assert r["result"]["isError"]


def test_afroly_conversion(app, client):
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
        cid = q1("SELECT id FROM campaigns LIMIT 1")["id"]
        ex("INSERT INTO ad_events(campaign_id,kind,placement,click_id,created_at) VALUES(?, 'click','dashboard','clk1','2026-01-01')", (cid,))
    k = _key(app, "conversion")
    h = {"Authorization": f"Bearer {k}"}
    assert client.post("/api/v1/ads/conversion", json={"kind": "signup", "click_id": "clk1", "event_id": "e1"}, headers=h).status_code == 200
    r = client.post("/api/v1/ads/conversion", json={"kind": "signup", "click_id": "clk1", "event_id": "e1"}, headers=h)
    assert r.get_json().get("duplicate")
    assert client.post("/api/v1/ads/conversion", json={"kind": "signup", "click_id": "zzz"}, headers=h).status_code == 404
    with app.app_context():
        assert val("SELECT COUNT(*) FROM ad_events WHERE kind='signup'") == 1


def test_webhook_valid_signature_settles_once(app, make_user):
    c, uid = make_user("whs@test.io")
    t = csrf_of(c, "/wallet")
    with app.app_context():
        set_setting("saaspay.webhook_secret", "sec", secret=True)
        ex("INSERT INTO payments(user_id,purpose,provider,operator,amount_xaf,currency,amount_local,coins,status,mode,created_at) VALUES(?,'coins','saaspay','MTN',500,'XAF',500,100,'pending','sandbox','2026-01-01')", (uid,))
        pid = q1("SELECT id FROM payments WHERE user_id=?", (uid,))["id"]
    body = json.dumps({"event": "transaction.success", "data": {"id": "tx-1", "amount": "500.00", "currency": "XAF", "metadata": {"payment_id": str(pid)}}}).encode()
    import time as _t
    ts = str(int(_t.time()))
    sig = hmac.new(b"sec", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    cl = app.test_client()
    for _ in range(2):
        r = cl.post("/webhooks/saaspay", data=body, content_type="application/json", headers={"X-Webhook-Signature": sig, "X-Webhook-Timestamp": ts})
        assert r.status_code == 200
    with app.app_context():
        assert wallet.coins(uid) == 100  # crédité une seule fois malgré le rejeu


def test_gift_accept_refuse_and_cash(app, make_user):
    a, aid = make_user("g1@test.io", "Ana", gender="woman", seeking="man")
    b, bid = make_user("g2@test.io", "Ben")
    with app.app_context():
        wallet.credit(bid, "coins_bought", 500, "t", 1, "gift-seed")
        gid = q1("SELECT id, price FROM gifts WHERE active=1 AND convertible=1 ORDER BY price LIMIT 1")
    t = csrf_of(b, "/gifts")
    b.post("/gifts/send", data=dict(csrf_token=t, to=aid, gift=gid["id"]))
    with app.app_context():
        assert wallet.coins(bid) == 500 - gid["price"]
        sid = q1("SELECT id FROM gift_sends WHERE from_id=?", (bid,))["id"]
    # refus -> remboursement
    t = csrf_of(a, "/me")
    a.post(f"/gifts/{sid}/respond", data=dict(csrf_token=t, act="refuse"))
    with app.app_context():
        assert wallet.coins(bid) == 500
        assert wallet.balance(aid, "cash_pending") == 0
    # second cadeau accepté -> AfroCash en attente (jamais disponible immédiatement)
    t = csrf_of(b, "/gifts")
    b.post("/gifts/send", data=dict(csrf_token=t, to=aid, gift=gid["id"]))
    with app.app_context():
        sid = q1("SELECT id FROM gift_sends WHERE from_id=? AND status='pending'", (bid,))["id"]
    t = csrf_of(a, "/me")
    a.post(f"/gifts/{sid}/respond", data=dict(csrf_token=t, act="accept"))
    with app.app_context():
        assert wallet.balance(aid, "cash_available") == 0
        assert wallet.balance(aid, "cash_pending") > 0
        # un double accept ne recrédite pas
    a.post(f"/gifts/{sid}/respond", data=dict(csrf_token=t, act="accept"))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM ledger WHERE idem=?", (f"gift:{sid}:cash",)) == 1


def test_promo_coins_never_become_cash(app, make_user):
    a, aid = make_user("pr1@test.io", "Ana", gender="woman", seeking="man")
    b, bid = make_user("pr2@test.io", "Ben")
    with app.app_context():
        wallet.grant_promo(bid, 500, "t", 1, "promo-seed")
        gid = q1("SELECT id FROM gifts WHERE active=1 AND convertible=1 ORDER BY price LIMIT 1")["id"]
    t = csrf_of(b, "/gifts")
    b.post("/gifts/send", data=dict(csrf_token=t, to=aid, gift=gid))
    with app.app_context():
        sid = q1("SELECT id FROM gift_sends WHERE from_id=?", (bid,))["id"]
    t = csrf_of(a, "/me")
    a.post(f"/gifts/{sid}/respond", data=dict(csrf_token=t, act="accept"))
    with app.app_context():
        assert wallet.balance(aid, "cash_pending") == 0  # cadeau payé en promo : aucun AfroCash


def test_withdrawal_requires_verified_identity_when_enabled(app, make_user):
    c, uid = make_user("wdv@test.io")
    with app.app_context():
        set_setting("feature.withdrawals", "1")
        ex("INSERT OR REPLACE INTO feature_flags(k,enabled) VALUES('feature.withdrawals',1)")
        ex("UPDATE countries SET finance_enabled=1 WHERE code='CM'")
        wallet.credit(uid, "cash_available", 30000, "t", 1, "wdv-seed")
    t = csrf_of(c, "/wallet")
    c.post("/wallet/payout-account", data=dict(csrf_token=t, operator="MTN", msisdn="+237670000000", holder="X"))
    with app.app_context():
        aid = q1("SELECT id FROM payout_accounts WHERE user_id=?", (uid,))["id"]
    t = csrf_of(c, "/wallet")
    c.post("/wallet/withdraw", data=dict(csrf_token=t, account=aid, amount=10000))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM withdrawals") == 0  # identité non vérifiée


def test_admin_cannot_view_verification_doc_without_audit(app, make_user):
    a, aid = make_user("adm2@test.io", role="admin")
    with app.app_context():
        vid = ex("INSERT INTO verifications(user_id,kind,file1,status,created_at) VALUES(?, 'photo','nofile.enc','pending','2026-01-01')", (aid,))
    assert a.get(f"/admin/verifications/{vid}/img/1").status_code == 404
    with app.app_context():
        assert q1("SELECT 1 FROM audit_log WHERE action='verif.view_document'")


def test_verification_badges_not_purchasable(app, make_user):
    c, uid = make_user("vb@test.io")
    with app.app_context():
        ex("UPDATE badges SET price_xaf=500 WHERE category='verification'")
    t = csrf_of(c, "/me/badges")
    r = c.post("/badges/buy/verified_photo", data=dict(csrf_token=t))
    assert r.status_code == 404


def test_withdrawal_needs_selfie_and_identity(app, make_user):
    c, uid = make_user("wd2@test.io")
    with app.app_context():
        set_setting("feature.withdrawals", "1")
        ex("INSERT OR REPLACE INTO feature_flags(k,enabled) VALUES('feature.withdrawals',1)")
        ex("UPDATE countries SET finance_enabled=1 WHERE code='CM'")
        wallet.credit(uid, "cash_available", 30000, "t", 1, "wd2-seed")
        ex("UPDATE users SET identity_verified=1, photo_verified=0 WHERE id=?", (uid,))
    t = csrf_of(c, "/wallet")
    c.post("/wallet/payout-account", data=dict(csrf_token=t, operator="MTN", msisdn="+237670000001", holder="X"))
    with app.app_context():
        aid = q1("SELECT id FROM payout_accounts WHERE user_id=?", (uid,))["id"]
        ex("UPDATE payout_accounts SET verified=1 WHERE id=?", (aid,))
    t = csrf_of(c, "/wallet")
    c.post("/wallet/withdraw", data=dict(csrf_token=t, account=aid, amount=10000))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM withdrawals") == 0  # identité OK mais selfie de profil non vérifié
        ex("UPDATE users SET photo_verified=1 WHERE id=?", (uid,))
    t = csrf_of(c, "/wallet")
    c.post("/wallet/withdraw", data=dict(csrf_token=t, account=aid, amount=10000))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM withdrawals") == 1


def test_mcp_user_moderation_tools(app, make_user):
    c, _ = make_user("mcp2@test.io")
    _, tid = make_user("tg2@test.io", "Cible2")
    k = _key(app, "read,admin:write")
    names = [t["name"] for t in rpc(c, k, "tools/list").get_json()["result"]["tools"]]
    assert {"list_users", "reactivate_user", "delete_user"} <= set(names)
    r = rpc(c, k, "tools/call", {"name": "list_users", "arguments": {"q": "Cible2"}}).get_json()
    assert "Cible2" in r["result"]["content"][0]["text"]
    rpc(c, k, "tools/call", {"name": "suspend_user", "arguments": {"user_id": tid, "confirm": True}})
    rpc(c, k, "tools/call", {"name": "reactivate_user", "arguments": {"user_id": tid, "confirm": True}})
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (tid,))["status"] == "active"
    r = rpc(c, k, "tools/call", {"name": "delete_user", "arguments": {"user_id": tid}}).get_json()
    assert "confirmation_required" in r["result"]["content"][0]["text"]
    rpc(c, k, "tools/call", {"name": "delete_user", "arguments": {"user_id": tid, "confirm": True}})
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (tid,))["status"] == "deleted"


def test_mcp_send_message_tool(app, make_user):
    from afrodate.blueprints import api
    from afrodate.db import q1
    _, aid = make_user("adm9@x.io", "Adm9", role="admin")
    _, uid = make_user("mem9@x.io", "Mem9")
    with app.app_context():
        assert "send_message" in api.TOOLS and api.TOOLS["send_message"][4] is True
        api.d_send_message({"user_id": uid, "body": "Salut"})
        assert q1("SELECT 1 FROM messages WHERE recipient_id=? AND body='Salut'", (uid,))
        assert api.d_admin_inbox({})["admin_id"]


def test_mcp_photo_tools_and_paging(app, make_user):
    from afrodate.blueprints import api
    _, uid = make_user("ph9@x.io", "Ph9")
    with app.app_context():
        assert api.d_photo_limits({})["photos.max_public"] == 10
        api.d_photo_limits_set({"photos.max_public": 4})
        assert api.d_photo_limits({})["photos.max_public"] == 4
        assert api.d_user_photos({"user_id": uid})["cap_public"] == 4
        assert len(api.d_list_users({"limit": 1, "page": 1})) == 1
        for n in ("photo_limits", "set_photo_limits", "user_photos"):
            assert n in api.TOOLS
        assert api.TOOLS["set_photo_limits"][4] is True


def test_mcp_key_in_url_for_chatgpt(app, client):
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
    k = _key(app, "read")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert client.post("/mcp?key=" + k, json=body).status_code == 200
    assert client.post("/mcp?key=nope", json=body).status_code == 401
    # la clé dans l'URL ne marche que pour /mcp, pas pour l'API REST
    assert client.get("/api/v1/stats?key=" + k).status_code == 401


def test_mcp_create_member(app, make_user):
    from afrodate.db import q1
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
    k = _key(app, "admin:write")
    c = app.test_client()
    args = {"display_name": "Kofi", "birthdate": "1985-01-01", "gender": "man", "seeking": "woman", "email": "kofi@ex.io", "terms_accepted": True}
    call = lambda a: rpc(c, k, "tools/call", {"name": "create_member", "arguments": a}).get_json()
    assert "confirm" in str(call(args)).lower()
    r = call({**args, "confirm": True})
    assert r["result"].get("isError") is not True and "temporary_password" in str(r)
    with app.app_context():
        assert q1("SELECT 1 FROM users WHERE email='kofi@ex.io'")
    assert call({**args, "confirm": True})["result"].get("isError") is True  # doublon


def test_mcp_photo_and_activate(app, make_user):
    import base64, io
    from PIL import Image
    from afrodate.db import q1, ex
    _c, uid = make_user("mem3@x.io", "Mem3")
    with app.app_context():
        ex("UPDATE users SET status='paused' WHERE id=?", (uid,))
    k = _key(app, "admin:write")
    c = app.test_client()
    buf = io.BytesIO(); Image.new("RGB", (60, 60), (10, 90, 200)).save(buf, "JPEG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    call = lambda n, a: rpc(c, k, "tools/call", {"name": n, "arguments": a}).get_json()
    assert call("add_user_photo", {"user_id": uid, "image_base64": b64, "confirm": True})["result"].get("isError") is not True
    assert call("activate_user", {"user_id": uid, "confirm": True})["result"].get("isError") is not True
    with app.app_context():
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
    assert u["status"] == "active" and u["main_photo"]


def test_mcp_public_link(app, make_user):
    from afrodate.db import ex
    _c, uid = make_user("pub1@x.io", "Pub1")
    with app.app_context():
        ex("UPDATE users SET main_photo='x.jpg', public_profile=0 WHERE id=?", (uid,))
    k = _key(app, "read")
    c = app.test_client()
    call = lambda n, a: rpc(c, k, "tools/call", {"name": n, "arguments": a}).get_json()
    r = str(call("user_public_link", {"user_id": uid}))
    assert "/p/" in r and "public_profile" in r
    kw = _key(app, "admin:write")
    r2 = rpc(c, kw, "tools/call", {"name": "set_profile_public", "arguments": {"user_id": uid, "confirm": True}}).get_json()
    assert "'public': True" in str(r2) or '"public": true' in str(r2).lower()


def test_multiple_goals_save_show_and_filter(app, make_user):
    from afrodate.db import q1, ex
    from afrodate.services import goals as gs
    a, aid = make_user("gl1@x.io", "Gl1")
    b, bid = make_user("gl2@x.io", "Gl2")
    with app.app_context():
        gs.save(bid, ["marriage", "friendship", "bogus", "partner"])
        u = q1("SELECT * FROM users WHERE id=?", (bid,))
        assert gs.keys_of(u) == ["marriage", "friendship", "partner"] and u["goal"] == "marriage"
        ex("UPDATE users SET main_photo='x.jpg', gender='woman', seeking='both', birthdate='1995-01-01', country_res='CM', public_profile=1 WHERE id=?", (bid,))
        ex("UPDATE users SET gender='man', seeking='both', birthdate='1990-01-01' WHERE id=?", (aid,))
    r = a.get("/discover?goal=partner")
    assert r.status_code == 200 and b"Gl2" in r.data and "Partenaire de vie".encode() in r.data
    assert b"Gl2" not in a.get("/discover?goal=travel").data
    assert b"Gl2" in a.get("/discover?who=gl2").data
    assert b"Gl2" not in a.get("/discover?who=zzz").data


def test_assign_goals_cli_only_fake_profiles(app, make_user):
    from afrodate.db import ex, q1
    from afrodate.services import goals as gs
    _c, real = make_user("real@x.io", "Real")
    with app.app_context():
        fake = ex("INSERT INTO users(email,display_name,role,status,created_at,is_synthetic) VALUES('f@demo.afrodate.org','Fake','user','active','2026-01-01',0)")
        sim = ex("INSERT INTO users(email,display_name,role,status,created_at,is_synthetic) VALUES('s@x.io','Sim','user','active','2026-01-01',1)")
    r = app.test_cli_runner().invoke(args=["assign-goals"])
    assert r.exit_code == 0 and "2 profils" in r.output
    with app.app_context():
        for uid in (fake, sim):
            n = len(gs.keys_of(q1("SELECT * FROM users WHERE id=?", (uid,))))
            assert 1 <= n <= 3
        assert gs.keys_of(q1("SELECT * FROM users WHERE id=?", (real,))) == []


def test_email_bonus_resend_and_gift_gating(app, make_user):
    import re
    from afrodate.db import ex, q1, set_setting, val
    from afrodate.services import giftrules, wallet
    from afrodate.blueprints.auth import make_token
    cs, sender = make_user("gs1@x.org")
    cr, rcpt = make_user("gr2@x.org", gender="woman", seeking="man")
    with app.app_context():
        # e-mail non confirmé -> ne peut pas recevoir
        ex("UPDATE users SET email_verified=0 WHERE id=?", (rcpt,))
        assert giftrules.can_receive(q1("SELECT * FROM users WHERE id=?", (rcpt,)))[1] == "email"
        # renvoi de l'e-mail
        t = re.search(r'name="csrf_token" value="([^"]+)"', cr.get("/me").get_data(as_text=True))
        assert t and "Renvoyer l" in cr.get("/me").get_data(as_text=True)
        assert cr.post("/me/email/resend", data={"csrf_token": t.group(1)}).status_code == 302
        tok = make_token(rcpt, "verify_email")
        before = wallet.summary(rcpt)
    cr.get(f"/verify-email/{tok}")
    with app.app_context():
        assert q1("SELECT email_verified FROM users WHERE id=?", (rcpt,))["email_verified"] == 1
        assert giftrules.can_receive(q1("SELECT * FROM users WHERE id=?", (rcpt,)))[0]
        # blocage par membre
        ex("UPDATE users SET gifts_blocked=1 WHERE id=?", (rcpt,))
        assert giftrules.can_receive(q1("SELECT * FROM users WHERE id=?", (rcpt,)))[1] == "blocked"
        ex("UPDATE users SET gifts_blocked=0 WHERE id=?", (rcpt,))
        # ancienneté minimale
        set_setting("gifts.recv_min_days", "7")
        assert giftrules.can_receive(q1("SELECT * FROM users WHERE id=?", (rcpt,)))[1] == "age"
        set_setting("gifts.recv_min_days", "0")


def test_mcp_gift_rules_and_newsletter(app, make_user):
    from afrodate.db import q1
    c = app.test_client()
    cu, uid = make_user("nl1@x.org")
    k = _key(app, "admin:write")
    import json as _j
    r = rpc(c, k, "tools/call", {"name": "set_user_gifts_blocked", "arguments": {"user_id": uid, "confirm": True}})
    assert r.status_code == 200 and "error" not in r.get_json()
    with app.app_context():
        assert q1("SELECT gifts_blocked FROM users WHERE id=?", (uid,))["gifts_blocked"] == 1
    r = rpc(c, k, "tools/call", {"name": "gift_rules", "arguments": {}})
    assert "require_email" in r.get_data(as_text=True)
    r = rpc(c, k, "tools/call", {"name": "newsletter_preview", "arguments": {}})
    assert "in_app" in r.get_data(as_text=True)


def test_blog_format_pagination_sitemap(app, make_user):
    make_user("blogt@x.org")
    from afrodate.db import ex
    from afrodate.services import blogfmt
    with app.app_context():
        for i in range(30):
            ex("INSERT INTO blog_posts(slug,lang,title,body,meta_descr,published,created_at) VALUES(?,?,?,?,?,1,?)",
               (f"art-{i}", "fr", f"Article {i}", "### Un titre\nDu **gras** et *italique*.\n\n- a\n- b\n\n***\n\nFin" + "\n\nparagraphe" * 8, "Résumé", f"2026-12-{(i % 28) + 1:02d} 10:00:00"))
    c = app.test_client()
    r = c.get("/blog").get_data(as_text=True)
    assert r.count('class="card blogcard"') == 25 and "?page=2" in r
    assert c.get("/blog?page=2").get_data(as_text=True).count('class="card blogcard"') == 5
    h = c.get("/blog/art-3").get_data(as_text=True)
    assert "###" not in h and "***" not in h and "<strong>gras</strong>" in h and "<h2>Un titre</h2>" in h
    assert "Créer mon profil gratuit" in h and "/static/img/blog/" in h
    sm = c.get("/sitemap.xml").get_data(as_text=True)
    assert "/blog/art-3" in sm and "/blog?page=2" in sm
    assert blogfmt.theme_for("dating-lagos-communication", "x") == "phone"


def test_blog_post_ui_follows_article_language(app, make_user):
    make_user("bloglang@x.org")
    from afrodate.db import ex
    with app.app_context():
        ex("INSERT INTO blog_posts(slug,lang,title,body,meta_descr,published,created_at) VALUES(?,?,?,?,?,1,?)",
           ("en-art", "en", "English article", "Some text.\n\n" * 8, "x", "2026-12-01 10:00:00"))
    h = app.test_client().get("/blog/en-art").get_data(as_text=True)
    assert "Créer mon profil gratuit" not in h and "Créer" not in h.split('class="blogcta')[1][:600]


def test_newsletter_unsubscribe_and_terms(app, make_user):
    from afrodate.db import ex, q1, q
    from afrodate.services import newsletter
    _c, uid = make_user("nl1@x.org")
    with app.app_context():
        ex("UPDATE users SET newsletter=1, email_verified=1, lang='en' WHERE id=?", (uid,))
        res = newsletter.send("Hello", "News body")
        assert res["emails"] >= 1
        row = q1("SELECT body FROM outbox WHERE target='nl1@x.org' ORDER BY id DESC LIMIT 1")
        assert "/unsubscribe/" in row["body"] and "Unsubscribe in one click" in row["body"]
        tok = newsletter.unsub_token(uid)
    c = app.test_client()
    assert "newsletter" in c.get(f"/unsubscribe/{tok}").get_data(as_text=True).lower()
    r = c.post(f"/unsubscribe/{tok}")
    assert r.status_code == 200
    with app.app_context():
        assert q1("SELECT newsletter FROM users WHERE id=?", (uid,))["newsletter"] == 0
    assert c.get("/unsubscribe/bad-token").status_code == 404
    assert "Actualités et offres" in c.get("/page/terms").get_data(as_text=True)
    assert "si vous l'avez accepté" in c.get("/page/terms").get_data(as_text=True).replace("&#39;", "'")


def test_schedule_profile_posts(app, make_user):
    from afrodate.db import ex, q1, q
    from afrodate.services import profile_share
    _c, a = make_user("ps1@x.org"); _c, b = make_user("ps2@x.org"); _c, c3 = make_user("ps3@x.org"); _c, d = make_user("ps4@x.org")
    with app.app_context():
        for u in (a, b, d):
            ex("UPDATE users SET fb_optin=1, main_photo='x.jpg' WHERE id=?", (u,))
        ex("UPDATE users SET main_photo='x.jpg' WHERE id=?", (c3,))  # inscrit seul, sans accord
        ex("UPDATE users SET main_photo=NULL WHERE id=?", (d,))      # pas de photo
        dry = profile_share.schedule_profiles([a, b, c3, d, a, 99999], "2030-01-01 09:00", 2, dry_run=True)
        assert len(dry["planned"]) == 2 and q1("SELECT COUNT(*) n FROM announcements WHERE kind='profile'")["n"] == 0
        r = profile_share.schedule_profiles([a, b, c3, d, a, 99999], "2030-01-01 09:00", 2)
        assert [p["scheduled_at"] for p in r["planned"]] == ["2030-01-01 09:00:00", "2030-01-03 09:00:00"]
        reasons = {s["user_id"]: s["reason"] for s in r["skipped"]}
        assert "sans accord" in reasons[c3] and "photo" in reasons[d] and "doublon" in reasons[a] and "introuvable" in reasons[99999]
        rows = q("SELECT status, consent FROM announcements WHERE kind='profile'")
        assert len(rows) == 2 and all(x["status"] == "scheduled" and x["consent"] == 1 for x in rows)
        ex("INSERT INTO audit_log(actor_id,action,target,created_at) VALUES(1,'user.create_assisted',?, '2030-01-01')", (str(c3),))
        adm = profile_share.schedule_profiles([c3], "2030-03-01 09:00", 1)  # créé par l'admin : inclus sans accord individuel
        assert len(adm["planned"]) == 1 and not adm["skipped"]
        again = profile_share.schedule_profiles([a], "2030-02-01 09:00", 1)
        assert not again["planned"] and "déjà" in again["skipped"][0]["reason"]


def test_admin_profile_queue_page(app, make_user):
    from afrodate.db import ex
    adm, aid = make_user("pq_adm@x.org", role="admin")
    _c, u = make_user("pq_u@x.org")
    with app.app_context():
        ex("UPDATE users SET fb_optin=1, main_photo='x.jpg' WHERE id=?", (u,))
    r = adm.get("/admin/profile-queue"); assert r.status_code == 200
    csrf = "x"
    import re
    tok = re.search(r'name="csrf_token" value="([^"]+)"', r.get_data(as_text=True))
    data = {"ids": f"{u} 99999", "start": "2030-01-01T09:00", "every_days": "2", "act": "preview"}
    if tok: data["csrf_token"] = tok.group(1)
    p = adm.post("/admin/profile-queue", data=data); assert p.status_code == 200 and "introuvable" in p.get_data(as_text=True)
    data["act"] = "schedule"; p = adm.post("/admin/profile-queue", data=data, follow_redirects=True)
    assert "2030-01-01 09:00" in p.get_data(as_text=True)
    page = adm.get("/admin/profile-queue").get_data(as_text=True)
    assert "2030-01-01 09:00" in page and "pq_u" not in page.replace("pq_u@x.org", "")
    data["act"] = "preview"; p = adm.post("/admin/profile-queue", data=data)
    assert "déjà programmé le 2030-01-01 09:00" in p.get_data(as_text=True)


def test_mcp_profile_queue_tools(app):
    from afrodate.blueprints import api
    assert {"schedule_profile_posts", "profile_queue", "unschedule_profile_post"} <= set(api.TOOLS)


def test_mcp_create_blog_post_image(app):
    from afrodate.blueprints import api
    props = api.TOOLS["create_blog_post"][1]["properties"]
    assert "image" in props
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
        base = {"slug": "img-test", "title": "T", "body": "Corps assez long pour un test.", "lang": "fr", "published": True}
        assert api.d_create_blog(dict(base, image="https://exemple.org/a.webp"))["image"] == "https://exemple.org/a.webp"
        assert val("SELECT image FROM blog_posts WHERE slug='img-test'") == "https://exemple.org/a.webp"
        api.d_create_blog(dict(base, title="T2"))                       # sans image : l'ancienne est conservée
        assert val("SELECT image FROM blog_posts WHERE slug='img-test'") == "https://exemple.org/a.webp"
        for bad in ("http://exemple.org/a.webp", "javascript:alert(1)", "https://x.org/a b.webp"):
            try:
                api.d_create_blog(dict(base, image=bad)); assert False, bad
            except ValueError:
                pass


def test_blog_share_daily(app, monkeypatch):
    from afrodate.services import blog_share, publiax
    sent = []
    monkeypatch.setattr(publiax, "send", lambda text, link, image: (sent.append((text, link, image)) or ("accepted", 200, "ok")))
    with app.test_request_context("/"):
        from afrodate import ensure_schema
        ensure_schema(app)
        for i, slug in enumerate(("a-un", "b-deux")):
            ex("INSERT INTO blog_posts(slug,lang,title,body,published,created_at) VALUES(?,?,?,?,1,'2026-01-01')",
               (slug, "fr", f"Titre {i}", "## Intro\n\nLa séduction devient fatigante lorsqu'on essaie d'impressionner à chaque phrase. Il est plus simple de créer un climat.\n\nSuite secrète de l'article."))
        t = blog_share.teaser(q1("SELECT body FROM blog_posts WHERE slug='a-un'")["body"])
        assert t.startswith("La séduction") and "secrète" not in t and "#" not in t
        assert blog_share.publish_next(force=True)["status"] == "published"
        assert blog_share.publish_next(force=True)["slug"] != sent and len(sent) == 2
        slugs = [r["slug"] for r in q("SELECT slug FROM blog_shares ORDER BY id")]
        assert set(slugs) == {"a-un", "b-deux"}                       # tour complet avant répétition
        assert "Lire l'article en entier" in sent[0][0] and "secrète" not in sent[0][0] and sent[0][2].startswith("http")
        assert blog_share.publish_next()["status"] in ("not_due", "paused")  # pas de doublon dans la journée / hors heure
        blog_share.set_config(enabled_=False)
        assert blog_share.publish_next()["status"] == "paused"


def test_admin_blog_share_page_and_mcp(app, make_user):
    adm, _ = make_user("bs_adm@x.org", role="admin")
    with app.app_context():
        ex("INSERT INTO blog_posts(slug,lang,title,body,published,created_at) VALUES('p-test','fr','Un titre','Un paragraphe assez long pour servir de début à la publication Facebook.',1,'2026-01-01')")
    r = adm.get("/admin/blog-share"); assert r.status_code == 200 and "Un titre" in r.get_data(as_text=True)
    from afrodate.blueprints import api
    assert {"blog_share_status", "blog_share_set", "blog_share_now"} <= set(api.TOOLS)
    with app.app_context():
        assert api.d_blog_share_status({})["articles_total"] >= 1
