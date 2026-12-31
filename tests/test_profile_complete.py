from afrodate.db import q, q1, val
from afrodate.services import profilecomplete as pc
from afrodate.services.core import compat_breakdown, compatibility
from conftest import csrf_of


def _post(c, path, data):
    tok = csrf_of(c, "/me")
    return c.post(path, data=dict(csrf_token=tok, **data), follow_redirects=False)


def _user(app, uid):
    with app.app_context():
        return q1("SELECT * FROM users WHERE id=?", (uid,))


def _sp(app, uid, key):
    with app.app_context():
        return pc.section_progress(q1("SELECT * FROM users WHERE id=?", (uid,)), key)


def _ov(app, uid):
    with app.app_context():
        return pc.overall(q1("SELECT * FROM users WHERE id=?", (uid,)))


def _coins(app, uid):
    with app.app_context():
        return val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND bucket='coins_promo' AND ref_type='profile'", (uid,))


def test_pages_render_and_start_low(app, make_user):
    c, uid = make_user("pc1@x.org", "Awa", gender="woman", seeking="man")
    assert c.get("/me/complete").status_code == 200
    for k in ("about", "intentions", "family", "lifestyle", "interests", "partner", "presentation", "media"):
        assert c.get(f"/me/complete/{k}").status_code == 200, k
    assert c.get("/me/complete/nope").status_code == 404
    assert c.get("/me").status_code == 200


def test_section_save_progress_and_prefill(app, make_user):
    c, uid = make_user("pc2@x.org", "Kofi")
    r = _post(c, "/me/complete/family", dict(marital="single", has_kids="no", want_kids="yes", accept_kids="any", ready_marry="maybe"))
    assert r.status_code == 302
    u = _user(app, uid)
    assert u["marital"] == "single"
    assert _sp(app, uid, "family") == 100
    assert 'value="single" selected' in c.get("/me/complete/family").get_data(as_text=True)  # prérempli
    # valeur invalide ignorée
    _post(c, "/me/complete/lifestyle", dict(smoke="bogus", sport="often"))
    x = pc.get_x(_user(app, uid))
    assert "smoke" not in x and x["sport"] == "often"


def test_optional_fields_not_required_and_interest_min(app, make_user):
    c, uid = make_user("pc3@x.org")
    _post(c, "/me/complete/about", dict(height="175", body="athletic", profession="Ingénieur", education="master", employment="employee", languages=["Français", "Anglais"]))
    assert _sp(app, uid, "about") == 100  # origines + nationalité facultatives
    _post(c, "/me/complete/interests", dict(interests=["voyages"]))
    assert _sp(app, uid, "interests") == 33
    _post(c, "/me/complete/interests", dict(interests=["voyages", "musique", "danse", "x-evil"]))
    u = _user(app, uid)
    assert _sp(app, uid, "interests") == 100 and "x-evil" not in u["interests"]


def test_rewards_idempotent_and_cumulative(app, make_user):
    c, uid = make_user("pc4@x.org")
    with app.app_context():
        base = pc.overall(q1("SELECT * FROM users WHERE id=?", (uid,)))
    # remplir 3 catégories complètes -> au moins le palier 25 %
    _post(c, "/me/complete/family", dict(marital="single", has_kids="no", want_kids="yes", accept_kids="any", ready_marry="yes"))
    _post(c, "/me/complete/lifestyle", dict(smoke="never", alcohol="never", sport="often", personality="calm", religion_importance="little", outing="both"))
    _post(c, "/me/complete/intentions", dict(relation_types=["serious", "marriage"]))
    pct = _ov(app, uid)
    assert pct >= 25 and _coins(app, uid) >= 10
    before = _coins(app, uid)
    _post(c, "/me/complete/intentions", dict(relation_types=["serious", "marriage"]))  # rejeu
    assert _coins(app, uid) == before
    # jamais d'argent : uniquement des coins promo
    with app.app_context():
        assert val("SELECT COUNT(*) FROM ledger WHERE user_id=? AND ref_type='profile' AND bucket!='coins_promo'", (uid,)) == 0


def test_full_profile_gives_100_coins_badge_without_identity(app, make_user):
    c, uid = make_user("pc5@x.org")
    _post(c, "/me/complete/about", dict(height="170", body="slim", profession="Prof", education="master", employment="employee", languages=["Français"]))
    _post(c, "/me/complete/intentions", dict(relation_types=["serious"]))
    _post(c, "/me/complete/family", dict(marital="single", has_kids="no", want_kids="yes", accept_kids="any", ready_marry="yes"))
    _post(c, "/me/complete/lifestyle", dict(smoke="never", alcohol="never", sport="often", personality="calm", religion_importance="little", outing="both"))
    _post(c, "/me/complete/interests", dict(interests=["voyages", "musique", "danse"]))
    _post(c, "/me/complete/partner", dict(age_min="25", age_max="40", pref_countries=["WORLD"], pref_distance="world", pref_marital=["single"], pref_langs=["Français"],
                                         pref_ldr="yes", relocate="maybe", intercultural="yes", qualities=["honesty", "humor"]))
    _post(c, "/me/complete/presentation", dict(bio="Joyeuse et ambitieuse", love_is="Confiance", ideal_partner_text="Sincère"))
    with app.app_context():
        from afrodate.db import ex
        ex("UPDATE users SET main_photo='a.jpg' WHERE id=?", (uid,))
        ex("INSERT INTO photos(user_id,file,private,created_at) VALUES(?,?,0,'2026-01-01')", (uid, "a.jpg"))
        ex("INSERT INTO photos(user_id,file,private,created_at) VALUES(?,?,0,'2026-01-01')", (uid, "b.jpg"))
        ex("UPDATE users SET phone_verified=1 WHERE id=?", (uid,))
    _post(c, "/me/complete/media", {})
    u = _user(app, uid)
    assert not u["identity_verified"] and _ov(app, uid) == 100
    assert _coins(app, uid) == 100
    with app.app_context():
        assert val("SELECT COUNT(*) FROM user_badges ub JOIN badges b ON b.id=ub.badge_id WHERE ub.user_id=? AND b.code='profile_complete'", (uid,)) == 1


def test_suggest_uses_only_user_answers(app, make_user):
    c, uid = make_user("pc6@x.org", "Ama")
    _post(c, "/me/complete/lifestyle", dict(personality="romantic"))
    h = c.get("/me/complete/presentation?suggest=1").get_data(as_text=True)
    assert "Ama" in h and "romantique" in h
    assert not pc.get_x(_user(app, uid)).get("love_is")  # rien enregistré par la simple suggestion


def test_compatibility_uses_new_answers_and_stays_bounded(app, make_user):
    c1, a = make_user("pc7a@x.org", "A")
    c2, b = make_user("pc7b@x.org", "B", gender="woman", seeking="man")
    for c in (c1, c2):
        _post(c, "/me/complete/intentions", dict(relation_types=["marriage"]))
        _post(c, "/me/complete/lifestyle", dict(smoke="never", alcohol="never", sport="often", personality="calm", religion_importance="very", outing="home"))
        _post(c, "/me/complete/interests", dict(interests=["voyages", "musique", "danse"]))
    with app.app_context():
        ua, ub = q1("SELECT * FROM users WHERE id=?", (a,)), q1("SELECT * FROM users WHERE id=?", (b,))
        cb = compat_breakdown(ua, ub)
        assert cb["parts"]["intent"] == 100 and cb["parts"]["interests"] == 100 and cb["parts"]["life"] == 100
        assert cb["score"] == compatibility(ua, ub) and 0 <= cb["score"] <= 100
    h = c1.get(f"/profile/{b}").get_data(as_text=True)
    assert "Détail de la compatibilité" in h


def test_register_goes_to_onboarding(client):
    from conftest import register
    r = register(client, "reg-pc@x.org", "Zoe")
    assert r.status_code == 302 and r.headers["Location"].endswith("/onboarding")


def test_wallet_blocks_withdrawal_until_identity_3_photos(app, make_user):
    from test_flow import img_bytes
    c, uid = make_user("wid@x.org")
    h = c.get("/wallet?tab=verification").get_data(as_text=True)
    assert 'name="front"' in h and 'name="selfie_id"' in h
    assert 'id="idm-up"' in h and 'id="idm-cam"' in h  # 2 options toujours affichées
    assert "back_cam" not in h and "ouvrez cette page sur votre téléphone" in h  # ordinateur : onglet caméra = message
    hm = c.get("/wallet?tab=verification", headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"}).get_data(as_text=True)
    assert 'name="front_cam"' in hm and 'name="back_cam"' in hm and 'name="selfie_id_cam"' in hm and "ouvrez cette page" not in hm
    assert "/wallet/withdraw" not in c.get("/wallet?tab=retrait").get_data(as_text=True)
    tok = csrf_of(c, "/wallet")
    # 2 photos seulement -> refus, rien d'enregistré
    c.post("/me/verify", data=dict(csrf_token=tok, kind="identity", next="wallet", front=(img_bytes(), "a.jpg"), back=(img_bytes(), "b.jpg")), content_type="multipart/form-data")
    with app.app_context():
        assert q1("SELECT 1 FROM verifications WHERE user_id=?", (uid,)) is None
    # 3 photos (la 2e prise à la caméra) -> en attente, retour sur le wallet
    r = c.post("/me/verify", data=dict(csrf_token=tok, kind="identity", next="wallet", front=(img_bytes(), "a.jpg"), back_cam=(img_bytes(), "b.jpg"), selfie_id_cam=(img_bytes(), "c.jpg")), content_type="multipart/form-data")
    assert r.status_code == 302 and "/wallet" in r.headers["Location"]
    with app.app_context():
        v = q1("SELECT * FROM verifications WHERE user_id=?", (uid,))
        assert v["status"] == "pending" and v["file1"] and v["file2"] and v["file3"]
    assert "en cours de vérification" in c.get("/wallet?tab=verification").get_data(as_text=True)
    # pas de doublon pendant l'examen
    c.post("/me/verify", data=dict(csrf_token=tok, kind="identity", front=(img_bytes(), "a.jpg"), back=(img_bytes(), "b.jpg"), selfie_id=(img_bytes(), "c.jpg")), content_type="multipart/form-data")
    with app.app_context():
        assert val("SELECT COUNT(*) FROM verifications WHERE user_id=?", (uid,)) == 1


def _upload_main(c, path="/me/complete/media", field="photo"):
    from test_flow import img_bytes
    tok = csrf_of(c, "/me")
    return c.post(path, data=dict(csrf_token=tok, **{field: (img_bytes(), "p.jpg")}), content_type="multipart/form-data")


def test_photo_needs_approval_and_stays_hidden(app, make_user):
    import os
    from afrodate.services import photos as ps
    c, uid = make_user("ph1@x.org", "Ama")
    o, oid = make_user("ph1o@x.org", "Autre", gender="woman", seeking="man")
    _upload_main(o)  # une photo déjà envoyée par un autre membre ne doit pas gêner
    _upload_main(c)
    with app.app_context():
        p = q1("SELECT * FROM photos WHERE user_id=?", (uid,))
        assert p["status"] == "pending" and p["is_main"] == 1
        assert q1("SELECT main_photo FROM users WHERE id=?", (uid,))["main_photo"] is None
        assert os.path.exists(os.path.join(app.config["UPLOAD_DIR"], "pending", p["file"]))
        assert not os.path.exists(os.path.join(app.config["UPLOAD_DIR"], "public", p["file"]))
    # fichier public inaccessible ; visible seulement par l'auteur
    assert o.get(f"/media/p/{p['file']}").status_code == 404
    assert o.get(f"/media/pending/{p['id']}").status_code == 404
    assert c.get(f"/media/pending/{p['id']}").status_code == 200
    assert "En attente d" in c.get("/me/complete/media").get_data(as_text=True)
    # nouvelle photo principale = remplace la précédente en attente (une seule en attente)
    _upload_main(c)
    with app.app_context():
        assert val("SELECT COUNT(*) FROM photos WHERE user_id=? AND status='pending' AND is_main=1", (uid,)) == 1
        pid = q1("SELECT id FROM photos WHERE user_id=?", (uid,))["id"]
        ps.approve(pid)
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        assert u["main_photo"] and os.path.exists(os.path.join(app.config["UPLOAD_DIR"], "public", u["main_photo"]))
    assert o.get(f"/media/p/{u['main_photo']}").status_code == 200
    # une photo changée ensuite attend de nouveau : l'ancienne reste affichée jusqu'à approbation
    old = u["main_photo"]
    _upload_main(c)
    with app.app_context():
        assert q1("SELECT main_photo FROM users WHERE id=?", (uid,))["main_photo"] == old


def test_reject_removes_file_and_notifies(app, make_user):
    import os
    from afrodate.services import photos as ps
    c, uid = make_user("ph2@x.org")
    _upload_main(c)
    with app.app_context():
        p = q1("SELECT * FROM photos WHERE user_id=?", (uid,))
        ps.reject(p["id"], "nudité")
        p2 = q1("SELECT * FROM photos WHERE id=?", (p["id"],))
        assert p2["status"] == "rejected" and p2["reason"] == "nudité"
        assert not os.path.exists(os.path.join(app.config["UPLOAD_DIR"], "pending", p["file"]))
        assert q1("SELECT main_photo FROM users WHERE id=?", (uid,))["main_photo"] is None
        assert q1("SELECT 1 FROM notifications WHERE user_id=? AND kind='photo_ko'", (uid,))


def test_nudity_rule_shown_on_every_upload_form(app, make_user, client):
    c, uid = make_user("ph3@x.org")
    for path in ("/me/profile", "/me/complete/media", "/onboarding?step=photo"):
        assert "nudité est interdite" in c.get(path).get_data(as_text=True), path
    assert 'type="file"' not in client.get("/register").get_data(as_text=True)  # la photo se demande après l'inscription


def test_admin_photo_queue_and_mcp_tools(app, make_user):
    from afrodate.security import sha
    import json
    c, uid = make_user("ph4@x.org")
    _upload_main(c)
    m, mid = make_user("mod4@x.org", role="moderator")
    h = m.get("/admin/photos").get_data(as_text=True)
    assert "/media/pending/" in h
    assert m.get("/admin/photos").status_code == 200 and c.get("/admin/photos").status_code in (302, 403, 404)
    with app.app_context():
        from afrodate.db import ex
        ex("INSERT INTO api_keys(name,key_hash,scopes,active,created_at) VALUES('t',?,'read,write',1,'2026-01-01')", (sha("secret-key"),))
        pid = q1("SELECT id FROM photos WHERE user_id=?", (uid,))["id"]
    hd = {"Authorization": "Bearer secret-key"}
    cl = app.test_client()

    def rpc(name, args):
        r = cl.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}, headers=hd)
        return r.get_json()["result"]
    lst = json.loads(rpc("list_pending_photos", {})["content"][0]["text"])
    assert lst and lst[0]["photo_id"] == pid
    v = rpc("view_pending_photos", {"photo_ids": [pid]})
    assert v["content"][0]["type"] == "text" and v["content"][1]["type"] == "image" and v["content"][1]["mimeType"] == "image/jpeg"
    assert not rpc("approve_photo", {"photo_id": pid}).get("isError")
    with app.app_context():
        assert q1("SELECT status FROM photos WHERE id=?", (pid,))["status"] == "ok"
        assert q1("SELECT main_photo FROM users WHERE id=?", (uid,))["main_photo"]
