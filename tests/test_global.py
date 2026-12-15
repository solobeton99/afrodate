from afrodate.db import ex, q, q1, val, now
from conftest import csrf_of


def test_home_is_french_by_default_and_slogan_per_language(app, client):
    r = client.get("/", headers={"Accept-Language": "en-US,en;q=0.9"}).get_data(as_text=True)
    assert 'lang="fr"' in r and "L&#39;amour sans frontières." in r
    assert "Black Love. No Borders." in client.get("/?lang=en").get_data(as_text=True)
    assert "O amor negro não tem fronteiras." in client.get("/?lang=pt-BR").get_data(as_text=True)
    assert "Amor sem fronteiras." in client.get("/?lang=pt").get_data(as_text=True)
    assert "El amor afro no tiene fronteras." in client.get("/?lang=es").get_data(as_text=True)


def test_market_seo_pages_and_countries(app, client):
    for slug in ("monde", "etats-unis", "royaume-uni", "bresil", "colombie", "jamaique", "caraibes", "france", "canada"):
        assert client.get(f"/rencontres/{slug}").status_code == 200, slug
    with app.app_context():
        assert val("SELECT COUNT(*) FROM countries WHERE code IN ('JM','HT','CO','EC','VE','NL','AU','AE')") == 8
        assert val("SELECT COUNT(*) FROM groups WHERE kind='culture'") >= 6


def test_community_travel_distance_filters(app, make_user):
    a, aid = make_user("g1@test.io", "Ana", gender="woman", seeking="man", country="BR", city="São Paulo")
    b, bid = make_user("g2@test.io", "Bob", gender="man", seeking="woman", country="US", city="Atlanta")
    t = csrf_of(a, "/me/profile")
    r = a.post("/me/profile", data=dict(csrf_token=t, display_name="Ana", gender="woman", seeking="man", country_res="BR", city="São Paulo",
                                         community="afro_brazilian", travel_country="US", distance_ok="1"))
    assert r.status_code in (200, 302)
    with app.app_context():
        u = q1("SELECT community, travel_country, distance_ok FROM users WHERE id=?", (aid,))
        assert (u["community"], u["travel_country"], u["distance_ok"]) == ("afro_brazilian", "US", 1)
    # valeurs invalides ignorées
    a.post("/me/profile", data=dict(csrf_token=csrf_of(a, "/me/profile"), display_name="Ana", gender="woman", seeking="man", community="xx", travel_country="ZZ"))
    with app.app_context():
        u = q1("SELECT community, travel_country, distance_ok FROM users WHERE id=?", (aid,))
        assert (u["community"], u["travel_country"], u["distance_ok"]) == (None, None, 0)
    a.post("/me/profile", data=dict(csrf_token=csrf_of(a, "/me/profile"), display_name="Ana", gender="woman", seeking="man", country_res="BR", community="afro_brazilian", travel_country="US", distance_ok="1"))
    page = b.get("/discover?community=afro_brazilian").get_data(as_text=True)
    assert "Ana" in page
    assert "Ana" in b.get("/discover?travel=US&distance=1").get_data(as_text=True)
    assert "Ana" not in b.get("/discover?community=afro_american").get_data(as_text=True)
    assert b.get("/profile/%d" % aid).status_code in (200, 302, 404)


def test_events_and_speed_filters(app, make_user):
    c, _me = make_user("e1@test.io", "Eva")
    _o, uid = make_user("e2@test.io", "Orga")
    with app.app_context():
        ex("INSERT INTO events(organizer_id,title,descr,kind,city,country,starts_at,status,public,lang,created_at) VALUES(?,?,?,?,?,?,?,'approved',1,?,?)",
           (uid, "Soirée Lagos", "x", "meetup", "Lagos", "NG", now(delta_days=3), "en", now()))
        ex("INSERT INTO events(organizer_id,title,descr,kind,city,country,starts_at,status,public,lang,created_at) VALUES(?,?,?,?,?,?,?,'approved',1,?,?)",
           (uid, "Noite Salvador", "x", "meetup", "Salvador", "BR", now(delta_days=3), "pt-BR", now()))
    p = c.get("/events?lang=pt-BR").get_data(as_text=True)
    assert "Noite Salvador" in p and "Soirée Lagos" not in p
    assert "Soirée Lagos" in c.get("/events?country=NG").get_data(as_text=True)
    assert "Noite Salvador" in c.get("/events?city=salv").get_data(as_text=True)
    assert c.get("/speed?country=BR&lang=pt-BR&city=x").status_code == 200
