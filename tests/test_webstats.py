import pytest

from afrodate.db import ex, now
from afrodate.services import charts, webstats


@pytest.fixture(autouse=True)
def _schema(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def _pv(path, vid, country, source="direct", device="mobile", ts=None, utm=None, utmm=None, ref=None):
    ex("INSERT INTO pageviews(path,vid,country,device,browser,source,utm,created_at,lang,os,ref_url,utmm) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
       (path, vid, country, device, "Chrome", source, utm, ts or now(), "fr", "Android", ref, utmm))


def test_classify_sources():
    c = webstats.classify
    assert c("direct")[0] == "Direct" and c("l.facebook.com") == ("Réseaux sociaux", "Facebook") and c("t.co")[1] == "X (Twitter)"
    assert c("google.com")[0] == "Recherche" and c("newsletter")[0] == "Campagnes" and c("blog.example.org")[0] == "Autres sites"
    assert c("exemple.com", "cpc")[0] == "Campagnes"
    assert webstats.normalize_path("/p/ABC123?x=1") == "/p/…" and webstats.normalize_path("/profile/45") == "/profile/#"
    assert webstats.country_of({"CF-IPCountry": "cm"}) == "CM" and webstats.country_of({"CF-IPCountry": "XX"}) is None
    assert webstats.flag("CM") == "🇨🇲" and webstats.country_name("CM") == "Cameroun"


def test_geoip_optional_fallback(monkeypatch):
    import sys
    import types

    class R:
        country_code = "fr"

    class G:
        def __init__(self, verbose=False): pass
        def lookup(self, ip): return R()
    monkeypatch.setitem(sys.modules, "geoip2fast", types.SimpleNamespace(GeoIP2Fast=G))
    monkeypatch.setitem(webstats._geo, "tried", False)
    monkeypatch.setitem(webstats._geo, "obj", None)
    assert webstats.country_of({}, "1.2.3.4") == "FR"  # sans en-tête CDN : base hors ligne


def test_overview_numbers_and_filters(app):
    with app.app_context():
        _pv("/", "a", "CM", "l.facebook.com"); _pv("/register", "a", "CM", "l.facebook.com"); _pv("/", "b", "FR", "google.com")
        _pv("/", "c", None, "direct"); _pv("/p/XYZ", "d", "CM", "facebook", utm="poster12", utmm="cpc")
        _pv("/", "old", "CM", ts="2020-01-01 10:00:00")
        o = webstats.overview(30)
        assert o["kpi"]["visitors"] == 4 and o["kpi"]["views"] == 5  # l'ancien (2020) est hors période
        assert o["kpi"]["bounce_pct"] == 75  # b, c, d n'ont vu qu'une page
        assert [c["code"] for c in o["countries"]][0] == "CM" and o["countries"][0]["visitors"] == 2
        assert o["mediums"]["Réseaux sociaux"] >= 1 and o["mediums"]["Recherche"] == 1 and o["mediums"]["Direct"] == 1
        assert dict(o["socials"])["Facebook"] == 1 and o["mediums"]["Campagnes"] == 1 and o["campaigns"][0]["name"] == "poster12"
        assert any(p["path"] == "/p/…" for p in o["pages"])
        assert sum(o["trend"]["views"]) == 5 and len(o["trend"]["labels"]) == 30
        f = webstats.overview(30, country="CM")
        assert f["kpi"]["visitors"] == 2 and f["kpi"]["views"] == 3
        assert webstats.overview(30, source="google.com")["kpi"]["visitors"] == 1
        assert len(webstats.overview(1)["trend"]["labels"]) == 24 and sum(sum(r) for r in o["heat"]) == 5
        assert sum(webstats.overview(30, tz=1)["hours"]) == 5


def test_charts_render_safe_svg():
    assert "<svg" in charts.line(["a", "b"], [("v", [1, 5], "#f00")]) and "<svg" in charts.bars(["1", "2"], [3, 4])
    assert "<svg" in charts.donut([("x<b>", 2), ("y", 3)]) and "x<b>" not in str(charts.donut([("x<b>", 2)]))  # libellés échappés
    assert "Pas encore" in charts.bars([], []) and "Pas encore" in charts.heatmap([[0] * 24 for _ in range(7)])
    assert "<svg" in charts.heatmap([[1] * 24 for _ in range(7)])


def test_admin_stats_page_and_csv(app, make_user):
    with app.app_context():
        _pv("/", "a", "CM", "l.facebook.com"); _pv("/", "b", "FR", "google.com")
    c, _ = make_user("st@t.io", "Adm", role="admin")
    for url in ("/admin/stats", "/admin/stats?days=1", "/admin/stats?days=7&country=CM", "/admin/stats?days=90&source=google.com&tz=1", "/admin/stats?days=abc"):
        r = c.get(url)
        assert r.status_code == 200, url
    html = c.get("/admin/stats").get_data(as_text=True)
    assert "Visiteurs par pays" in html and "<svg" in html and "Cameroun" in html
    csv = c.get("/admin/stats?format=csv")
    assert csv.status_code == 200 and "Cameroun" in csv.get_data(as_text=True)
    u, _ = make_user("st2@t.io", "Simple")
    assert u.get("/admin/stats").status_code == 403


def test_pageview_recording_enriched(app, client):
    r = client.get("/", headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) Chrome/120 Mobile Safari", "CF-IPCountry": "CM", "Accept-Language": "fr-FR,fr;q=0.9",
                                 "Referer": "https://l.facebook.com/l.php?u=zzz"})
    assert r.status_code == 200
    with app.app_context():
        from afrodate.db import q1
        row = q1("SELECT * FROM pageviews ORDER BY id DESC LIMIT 1")
        assert row["country"] == "CM" and row["lang"] == "fr" and row["os"] == "Android" and row["source"] == "l.facebook.com" and row["ref_url"] == "l.facebook.com/l.php"
        assert "ip" not in row.keys()  # aucune adresse IP stockée


def test_mcp_web_stats(app, client):
    from test_extras import _key
    from test_mcp_new import call
    with app.app_context():
        _pv("/", "a", "CM", "l.facebook.com")
    out = call(client, _key(app, "read"), "web_stats", {"days": 7, "country": "CM"})[1]
    assert out["kpi"]["visitors"] == 1 and out["countries"][0]["code"] == "CM" and "heat" not in out
