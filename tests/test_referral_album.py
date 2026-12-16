import io
import os

import pytest
from conftest import csrf_of
from afrodate.db import ex, q1, set_setting, val, now
from afrodate.services import album, referral, wallet


@pytest.fixture(autouse=True)
def _s(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def _pay(app, uid, xaf=5000, coins=1000):
    with app.app_context():
        pid = ex("INSERT INTO payments(user_id,purpose,amount_xaf,coins,status,created_at) VALUES(?,?,?,?,'success',?)", (uid, "coins", xaf, coins, now()))
        return q1("SELECT * FROM payments WHERE id=?", (pid,))


def test_commission_pending_then_refund(app, make_user):
    a, aid = make_user("pa@x.io", "Parrain")
    b, bid = make_user("fi@x.io", "Filleul Test")
    with app.app_context():
        ex("UPDATE users SET referred_by=? WHERE id=?", (aid, bid))
        ex("INSERT INTO referrals(referrer_id,referred_id,created_at) VALUES(?,?,?)", (aid, bid, now()))
        p = q1("SELECT * FROM users WHERE id=?", (bid,))
    pay = _pay(app, bid, 5000)
    with app.app_context():
        assert referral.on_payment_success(pay) == 500  # 10 %
        assert referral.on_payment_success(pay) == 0  # idempotent
        assert wallet.balance(aid, "cash_pending") == 500
        d = referral.dashboard(aid)
        assert d["total"] == 1 and d["rows"][0]["name"] == "Filleul" and d["pending"] == 100 and d["buyers"] == 1
        referral.on_refund(pay["id"])
        assert wallet.balance(aid, "cash_pending") == 0
        assert referral.dashboard(aid)["earned"] == 0


def test_no_commission_without_referrer_or_same_device(app, make_user):
    a, aid = make_user("s1@x.io", "A")
    b, bid = make_user("s2@x.io", "B")
    pay = _pay(app, bid)
    with app.app_context():
        assert referral.on_payment_success(pay) == 0  # pas de parrain
        ex("UPDATE users SET referred_by=?, reg_fp='same' WHERE id=?", (aid, bid))
        ex("UPDATE users SET reg_fp='same' WHERE id=?", (aid,))
        assert referral.on_payment_success(pay) == 0  # même appareil


def test_referral_page_renders(app, make_user):
    a, aid = make_user("rp@x.io", "A")
    r = a.get("/me/referral")
    assert r.status_code == 200 and "10 %".encode() in r.data


def _seller(app, make_user, email, photos=3):
    c, uid = make_user(email, "Vendeuse", gender="woman", seeking="man")
    with app.app_context():
        ex("UPDATE users SET photo_verified=1, main_photo='m.jpg' WHERE id=?", (uid,))
        os.makedirs(os.path.join(app.config["UPLOAD_DIR"], "private"), exist_ok=True)
        from PIL import Image
        for i in range(photos):
            Image.new("RGB", (200, 200), (200, 50 + i, 90)).save(os.path.join(app.config["UPLOAD_DIR"], "private", f"p{uid}_{i}.jpg"))
            ex("INSERT INTO photos(user_id,file,private,status,created_at) VALUES(?,?,1,'ok',?)", (uid, f"p{uid}_{i}.jpg", now()))
    return c, uid


def test_album_sale_flow(app, make_user):
    s, sid = _seller(app, make_user, "al1@x.io")
    v, vid = make_user("al2@x.io", "Acheteur")
    with app.app_context():
        ok, _ = album.can_sell(q1("SELECT * FROM users WHERE id=?", (sid,)))
        assert ok
        ex("UPDATE users SET album_price=100 WHERE id=?", (sid,))
        assert not album.has_access(sid, vid)
        from afrodate.services.wallet import InsufficientFunds
        with pytest.raises(InsufficientFunds):
            album.buy(q1("SELECT * FROM users WHERE id=?", (vid,)), q1("SELECT * FROM users WHERE id=?", (sid,)))
        wallet.credit(vid, "coins_bought", 150, "test", 1, "t-alb")
        album.buy(q1("SELECT * FROM users WHERE id=?", (vid,)), q1("SELECT * FROM users WHERE id=?", (sid,)))
        assert album.has_access(sid, vid)
        # 100 AfroCoins achetés × 5 FCFA × 70 % = 350 FCFA en attente pour la vendeuse
        assert wallet.balance(sid, "cash_pending") == 350
        album.buy(q1("SELECT * FROM users WHERE id=?", (vid,)), q1("SELECT * FROM users WHERE id=?", (sid,)))  # idempotent
        assert wallet.balance(sid, "cash_pending") == 350 and wallet.coins(vid) == 50
    r = v.get(f"/profile/{sid}")
    assert b"/media/private/" in r.data


def test_album_requires_verified_and_photos(app, make_user):
    c, uid = make_user("al3@x.io", "X", gender="woman", seeking="man")
    with app.app_context():
        ok, why = album.can_sell(q1("SELECT * FROM users WHERE id=?", (uid,)))
        assert not ok and "vérifier" in why
    r = c.post("/me/album/price", data={"price": "100", "csrf_token": csrf_of(c, "/me/album")})
    with app.app_context():
        assert (q1("SELECT album_price FROM users WHERE id=?", (uid,))["album_price"] or 0) == 0


def test_album_watermark_served_to_viewer_only(app, make_user):
    s, sid = _seller(app, make_user, "al4@x.io")
    v, vid = make_user("al5@x.io", "Visiteur")
    with app.app_context():
        ex("UPDATE users SET album_price=0 WHERE id=?", (sid,))
        ex("INSERT INTO album_access(owner_id,viewer_id,status) VALUES(?,?,'granted')", (sid, vid))
    import re
    h = v.get(f"/profile/{sid}").get_data(as_text=True)
    u = re.search(r'src="(/media/private/[^"]+)"', h).group(1)
    r = v.get(u)
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    with open(os.path.join(app.config["UPLOAD_DIR"], "private", f"p{sid}_0.jpg"), "rb") as fh:
        assert r.data != fh.read()  # filigrane appliqué
