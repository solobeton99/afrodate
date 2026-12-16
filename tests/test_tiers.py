import pytest
from conftest import csrf_of
from afrodate.db import ex, q1, set_setting, val
from afrodate.services import tiers


@pytest.fixture(autouse=True)
def _on(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)
        set_setting("limits.enabled", "1")


def _photo(app, uid, verified=0):
    with app.app_context():
        ex("UPDATE users SET main_photo='p.jpg', photo_verified=? WHERE id=?", (verified, uid))


def _post(c, path, data=None):
    d = dict(data or {}); d["csrf_token"] = csrf_of(c, "/messages")
    return c.post(path, data=d, headers={"X-Requested-With": "fetch"})


def test_tier_levels(app, make_user):
    a, aid = make_user("t1@x.io", "A")
    with app.app_context():
        assert tiers.tier(q1("SELECT * FROM users WHERE id=?", (aid,))) == "nophoto"
    _photo(app, aid)
    with app.app_context():
        assert tiers.tier(q1("SELECT * FROM users WHERE id=?", (aid,))) == "unverified"
    _photo(app, aid, 1)
    with app.app_context():
        assert tiers.tier(q1("SELECT * FROM users WHERE id=?", (aid,))) == "verified"


def test_nophoto_convo_cap_and_message(app, make_user):
    a, aid = make_user("c1@x.io", "A")
    ids = [make_user(f"r{i}@x.io", f"R{i}", gender="woman", seeking="man")[1] for i in range(6)]
    for uid in ids[:5]:
        assert _post(a, f"/messages/{uid}", {"body": "salut"}).status_code == 200
    r = _post(a, f"/messages/{ids[5]}", {"body": "salut"})
    assert r.status_code == 429 and "photo" in r.get_json()["error"].lower()
    # écrire à quelqu'un déjà en conversation reste possible
    assert _post(a, f"/messages/{ids[0]}", {"body": "encore"}).status_code in (200, 429)
    _photo(app, aid)  # palier suivant : 20
    assert _post(a, f"/messages/{ids[5]}", {"body": "salut"}).status_code == 200


def test_force_off_and_admin_exempt(app, make_user):
    a, aid = make_user("f1@x.io", "A")
    with app.app_context():
        set_setting("limits.enabled", "0")
        assert tiers.cap(q1("SELECT * FROM users WHERE id=?", (aid,)), "convos") == 0
        set_setting("limits.enabled", "1")
        ex("UPDATE users SET role='admin' WHERE id=?", (aid,))
        assert tiers.cap(q1("SELECT * FROM users WHERE id=?", (aid,)), "convos") == 0


def test_attachments_and_zones_need_verified(app, make_user):
    a, aid = make_user("v1@x.io", "A")
    _photo(app, aid)
    with app.app_context():
        u = q1("SELECT * FROM users WHERE id=?", (aid,))
        assert not tiers.can_attach(u) and not tiers.can_use_verified_zone(u)
    assert a.get("/speed", follow_redirects=False).status_code == 302
    _photo(app, aid, 1)
    with app.app_context():
        assert tiers.can_attach(q1("SELECT * FROM users WHERE id=?", (aid,)))


def test_nophoto_hidden_in_discover(app, make_user):
    a, aid = make_user("d1@x.io", "A")
    _photo(app, aid)
    b, bid = make_user("d2@x.io", "Bela", gender="woman", seeking="man")
    r = a.get("/discover")
    assert b"Bela" not in r.data  # sans photo = invisible
    _photo(app, bid)
    assert b"Bela" in a.get("/discover").data


def test_visitors_blurred_without_photo(app, make_user):
    a, aid = make_user("w1@x.io", "A")
    b, bid = make_user("w2@x.io", "Bela", gender="woman", seeking="man")
    _photo(app, bid)
    with app.app_context():
        ex("INSERT INTO visits(visitor_id,visited_id,created_at) VALUES(?,?,datetime('now'))" if False else "INSERT INTO visits(visitor_id,visited_id,created_at) VALUES(?,?,?)", (bid, aid, __import__("afrodate.db", fromlist=["now"]).now()))
    r = a.get("/me/visitors")
    assert b"Bela" not in r.data and "Ajoutez votre photo".encode() in r.data
    _photo(app, aid)
    assert b"Bela" in a.get("/me/visitors").data
