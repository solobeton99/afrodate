import io
import os
import re

from PIL import Image

from afrodate.db import q, q1, val, ex
from conftest import csrf_of, login, register


def img_bytes(color=(200, 50, 90)):
    b = io.BytesIO()
    Image.new("RGB", (400, 500), color).save(b, "JPEG")
    b.seek(0)
    return b


def test_full_journey(app, make_user):
    # inscription réelle via formulaire
    c = app.test_client()
    r = register(c, "journey@test.io", "Julie", gender="woman", seeking="man")
    assert r.status_code in (302, 303)
    t = csrf_of(c, "/me/profile")
    r = c.post("/me/profile", data=dict(csrf_token=t, display_name="Julie", gender="woman", seeking="man", country_res="CM", city="Douala", bio="Salut", interests="musique,voyage",
                                         photo=(img_bytes(), "p.jpg"), private_album=(img_bytes((1, 2, 3)), "x.jpg")), content_type="multipart/form-data")
    assert r.status_code in (302, 303)
    with app.app_context():
        from afrodate.services import photos as ps
        u = q1("SELECT * FROM users WHERE email='journey@test.io'")
        assert not u["main_photo"]  # rien de visible avant approbation
        pend = q("SELECT * FROM photos WHERE user_id=? AND status='pending'", (u["id"],))
        assert len(pend) >= 2
        for ph in pend:
            ps.approve(ph["id"])
        u = q1("SELECT * FROM users WHERE email='journey@test.io'")
        assert u["main_photo"]
        priv = q1("SELECT * FROM photos WHERE user_id=? AND private=1", (u["id"],))
        assert priv
    # un homme la trouve, voit sa photo publique mais pas l'album privé
    d, did = make_user("dude@test.io", "Dede")
    html = d.get(f"/profile/{u['id']}").get_data(as_text=True)
    assert "/media/p/" in html and "/media/private/" not in html
    assert d.get(f"/media/p/{u['main_photo']}").status_code == 200
    # demande d'accès, acceptation
    t = csrf_of(d, f"/profile/{u['id']}")
    d.post(f"/profile/{u['id']}/album", data=dict(csrf_token=t, act="request"))
    t = csrf_of(c, "/me/album")
    c.post("/me/album", data=dict(csrf_token=t, act="grant", viewer=did))
    html = d.get(f"/profile/{u['id']}").get_data(as_text=True)
    m = re.search(r"/media/private/([^\"]+)", html)
    assert m and d.get(m.group(0)).status_code == 200
    # un tiers ne peut pas réutiliser un lien signé
    e, _ = make_user("third@test.io", "Tiers")
    assert e.get(m.group(0)).status_code in (403, 404)
    # recherche + like mutuel => match
    html = d.get("/discover?country=CM").get_data(as_text=True)
    assert "Julie" in html
    t = csrf_of(d, "/discover")
    d.post(f"/like/{u['id']}", data=dict(csrf_token=t))
    t = csrf_of(c, "/discover")
    r = c.post(f"/like/{did}", data=dict(csrf_token=t), headers={"X-Requested-With": "fetch"})
    assert b"Dede" in c.get("/matches").data


def test_identity_documents_encrypted_at_rest(app, make_user):
    c, uid = make_user("idv@test.io")
    t = csrf_of(c, "/me/verify")
    r = c.post("/me/verify", data=dict(csrf_token=t, kind="identity", front=(img_bytes(), "r.jpg"), back=(img_bytes(), "v.jpg"), selfie_id=(img_bytes(), "s.jpg")), content_type="multipart/form-data")
    assert r.status_code in (302, 303)
    with app.app_context():
        v = q1("SELECT * FROM verifications WHERE user_id=?", (uid,))
        assert v and v["file1"].endswith(".enc") and v["file2"].endswith(".enc") and v["file3"].endswith(".enc")
        raw = open(os.path.join(app.config["UPLOAD_DIR"], "verif", v["file1"]), "rb").read()
        assert raw[:2] != b"\xff\xd8"  # pas un JPEG en clair
    # un modérateur approuve : badge identité, document purgé si rétention 0
    m, mid = make_user("mod@test.io", role="moderator")
    t = csrf_of(m, "/admin/verifications")
    r = m.post(f"/admin/verifications/{v['id']}/decide", data=dict(csrf_token=t, act="approve", majority="1", coherence="1", face="1", validity="1"))
    with app.app_context():
        assert q1("SELECT identity_verified FROM users WHERE id=?", (uid,))["identity_verified"] == 1
        assert q1("SELECT 1 FROM audit_log WHERE action='verif.approved'")


def test_identity_approval_requires_all_checks(app, make_user):
    c, uid = make_user("idv2@test.io")
    t = csrf_of(c, "/me/verify")
    c.post("/me/verify", data=dict(csrf_token=t, kind="identity", front=(img_bytes(), "r.jpg"), back=(img_bytes(), "v.jpg"), selfie_id=(img_bytes(), "s.jpg")), content_type="multipart/form-data")
    m, _ = make_user("mod2@test.io", role="moderator")
    with app.app_context():
        vid = q1("SELECT id FROM verifications WHERE user_id=?", (uid,))["id"]
    t = csrf_of(m, "/admin/verifications")
    m.post(f"/admin/verifications/{vid}/decide", data=dict(csrf_token=t, act="approve", majority="1"))
    with app.app_context():
        assert q1("SELECT identity_verified FROM users WHERE id=?", (uid,))["identity_verified"] == 0


def test_account_deletion_and_export(app, make_user):
    c, uid = make_user("del@test.io")
    r = c.get("/me/export")
    assert r.status_code == 200 and b"del@test.io" in r.data
    t = csrf_of(c, "/me/settings")
    c.post("/me/delete", data=dict(csrf_token=t, password="motdepasse1"))
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (uid,))["status"] == "deleted"
    assert c.get("/me").status_code in (302, 401, 403)


def test_two_factor_login(app, make_user):
    from afrodate.security import totp
    c, uid = make_user("tf@test.io")
    r = c.get("/settings/2fa")
    sec = re.search(r"<code>([A-Z2-7]+)</code>", r.get_data(as_text=True)).group(1)
    t = csrf_of(c, "/settings/2fa")
    c.post("/settings/2fa", data=dict(csrf_token=t, act="enable", code=totp(sec)))
    c2 = app.test_client()
    r = login(c2, "tf@test.io")
    assert r.status_code in (302, 303) and "2fa" in r.headers["Location"]
    assert c2.get("/discover").status_code in (302, 303)  # pas encore authentifié
    t = csrf_of(c2, "/login/2fa")
    c2.post("/login/2fa", data=dict(csrf_token=t, code=totp(sec)))
    assert c2.get("/discover").status_code == 200
