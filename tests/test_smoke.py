"""Parcourt toutes les pages GET (membre, admin, public) : aucune ne doit renvoyer 500."""
from afrodate import ensure_schema


def _routes(app, prefix_skip=()):
    out = []
    for r in app.url_map.iter_rules():
        if "GET" not in r.methods or r.arguments or r.endpoint == "static":
            continue
        if any(r.rule.startswith(p) for p in prefix_skip):
            continue
        out.append(r.rule)
    return sorted(set(out))


def test_public_pages(app, client):
    with app.app_context():
        ensure_schema(app)
    for path in ["/", "/rencontres", "/blog", "/page/about", "/page/how", "/page/safety", "/page/terms", "/page/legal", "/sitemap.xml", "/robots.txt", "/manifest.webmanifest", "/sw.js", "/offline", "/health", "/login", "/register", "/forgot", "/rencontres/cameroun", "/api/docs"]:
        r = client.get(path)
        assert r.status_code == 200, (path, r.status_code)


def test_member_pages(app, make_user):
    c, uid = make_user("m1@test.io", "Alice", gender="woman", seeking="man")
    make_user("m2@test.io", "Bob")
    bad = []
    skip = ("/admin", "/auth/", "/logout", "/mcp", "/api/v1", "/health", "/messages/media", "/swipe/next")
    for path in _routes(app, skip):
        r = c.get(path)
        if r.status_code >= 500:
            bad.append((path, r.status_code))
    assert not bad, bad
    r = c.get("/profile/2")
    assert r.status_code == 200
    r = c.get("/messages/2")
    assert r.status_code == 200
    assert c.get("/swipe/next").status_code == 200


def test_admin_pages(app, make_user):
    c, uid = make_user("adm@test.io", "Admin", role="admin")
    bad = []
    for path in _routes(app):
        if not path.startswith("/admin"):
            continue
        r = c.get(path)
        if r.status_code >= 500:
            bad.append((path, r.status_code))
    for name in ["countries", "currencies", "packs", "gifts", "badges", "boosts", "ai_features", "campaigns", "blog", "seo", "pages", "templates", "promo", "groups", "flags"]:
        for p in (f"/admin/m/{name}", f"/admin/m/{name}/new"):
            r = c.get(p)
            if r.status_code >= 500:
                bad.append((p, r.status_code))
    assert not bad, bad
