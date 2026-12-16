import pytest

from afrodate.db import ex, q1, now
from afrodate.services import visits


@pytest.fixture(autouse=True)
def _schema(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def _visit(a, b, ts=None):
    ex("INSERT INTO visits(visitor_id,visited_id,created_at) VALUES(?,?,?)", (a, b, ts or now()))


def _me(uid):
    return q1("SELECT * FROM users WHERE id=?", (uid,))


def test_list_count_hidden_blocked_and_consistency(app, make_user):
    c, me = make_user("v0@t.io", "Moi")
    _, a = make_user("v1@t.io", "Awa"); _, b = make_user("v2@t.io", "Bibi"); _, h = make_user("v3@t.io", "Cachee"); _, k = make_user("v4@t.io", "Bloque")
    with app.app_context():
        for x in (a, b, h, k):
            _visit(x, me)
        _visit(a, me)  # 2e visite d'Awa
        ex("UPDATE users SET show_visitors=0 WHERE id=?", (h,))  # se cache
        ex("INSERT INTO blocks(user_id,blocked_id,created_at) VALUES(?,?,?)", (me, k, now()))  # bloqué APRÈS sa visite
        m = _me(me)
        names = {r["display_name"]: r["n"] for r in visits.listing(m, 30)}
        assert names == {"Awa": 2, "Bibi": 1}  # ni cachée, ni bloquée
        assert visits.count(m, 7) == 2 == len(names)  # le chiffre du tableau de bord = la liste
        assert "à l'instant" in visits.ago(now()) and visits.ago(None) == ""


def test_visit_window_and_new_badge_page(app, make_user):
    c, me = make_user("w0@t.io", "Moi")
    _, a = make_user("w1@t.io", "Awa"); _, b = make_user("w2@t.io", "Ancien")
    with app.app_context():
        _visit(a, me); _visit(b, me, "2020-01-01 10:00:00")
        assert visits.count(_me(me), 7) == 1 and visits.count(_me(me), 30) == 1
    html = c.get("/me/visitors?days=7").get_data(as_text=True)
    assert "Awa" in html and "Ancien" not in html and "Nouveau" in html
    with app.app_context():
        assert _me(me)["visits_seen_at"]  # la consultation est enregistrée
    html2 = c.get("/me/visitors").get_data(as_text=True)
    assert "Awa" in html2 and "Nouveau</span>" not in html2.split("Awa")[1][:600]  # plus « nouveau » à la 2e consultation


def test_pagination(app, make_user):
    c, me = make_user("p0@t.io", "Moi")
    with app.app_context():
        for i in range(1, 27):  # insertion directe (évite la limite de connexions du test)
            x = ex("INSERT INTO users(email,password_hash,display_name,role,status,email_verified,created_at) VALUES(?,?,?,'user','active',1,?)", (f"p{i}@t.io", "x", f"M{i}", now()))
            _visit(x, me)
    assert "1 / 2" in c.get("/me/visitors").get_data(as_text=True)
    assert "2 / 2" in c.get("/me/visitors?page=2").get_data(as_text=True)


def test_grouped_notification(app, make_user):
    from afrodate.services import notify
    c, me = make_user("n0@t.io", "Moi")
    vs = [make_user(f"n{i}@t.io", f"V{i}")[1] for i in range(1, 5)]
    with app.app_context():
        for x in vs[:2]:
            _visit(x, me)
        assert visits.notify_new_visitors() == 0  # sous le seuil (3)
        _visit(vs[2], me); _visit(vs[3], me)
        ex("UPDATE users SET show_visitors=0 WHERE id=?", (vs[3],))  # cachée : jamais comptée
        assert visits.notify_new_visitors() == 1
        n = q1("SELECT * FROM notifications WHERE user_id=? AND kind='visits'", (me,))
        assert n and "3 personnes ont regardé" in n["body"] and "V1" not in n["body"]  # aucun nom
        assert visits.notify_new_visitors() == 0  # au plus une fois par 24 h


def test_notification_respects_opt_out_and_mcp(app, client, make_user):
    import json
    from test_extras import _key
    from test_mcp_new import call
    c, me = make_user("o0@t.io", "Moi")
    vs = [make_user(f"o{i}@t.io", f"V{i}")[1] for i in range(1, 4)]
    with app.app_context():
        for x in vs:
            _visit(x, me)
        ex("UPDATE users SET notif_prefs=? WHERE id=?", (json.dumps({"in_visits": False}), me))
        visits.notify_new_visitors()
        assert q1("SELECT 1 FROM notifications WHERE user_id=? AND kind='visits'", (me,)) is None
    out = call(client, _key(app, "read"), "profile_visits_stats")[1]
    assert out["7j"]["visites"] == 3 and "membres_qui_se_cachent" in out and "V1" not in str(out)
