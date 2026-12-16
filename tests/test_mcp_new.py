import json

from afrodate.db import ex, q1, setting
from test_extras import _key, rpc


import pytest


@pytest.fixture(autouse=True)
def _schema(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def call(c, k, name, args=None):
    r = rpc(c, k, "tools/call", {"name": name, "arguments": args or {}})
    res = r.get_json()["result"]
    txt = res["content"][0]["text"]
    return res, (json.loads(txt) if txt.startswith(("{", "[")) else txt)


def _ann(app, uid, consent=1):
    with app.app_context():
        return ex("INSERT INTO announcements(user_id,title,body,slug,status,consent,kind,created_at) VALUES(?,?,?,?,'pending',?,'profile','2026-01-01')", (uid, "T", "Corps", "sl" + str(uid), consent))


def test_new_tools_listed(app, client):
    k = _key(app, "read")
    names = {t["name"] for t in rpc(client, k, "tools/list").get_json()["result"]["tools"]}
    assert {"list_announcements", "view_announcement", "approve_announcement", "reject_announcement", "facebook_share_stats",
            "get_integrations", "set_integrations", "list_short_links", "create_short_link", "test_shortio"} <= names


def test_announcement_flow_and_confirmation(app, client, make_user):
    _c, uid = make_user("mcp1@t.io", "Awa")
    aid = _ann(app, uid)
    kr, kw = _key(app, "read"), _key(app, "read,write")
    assert call(client, kr, "list_announcements")[1][0]["id"] == aid
    assert call(client, kw, "view_announcement", {"announcement_id": aid})[1]["status"] == "pending"
    # lecture seule : approbation refusée
    assert "Permission" in call(client, kr, "approve_announcement", {"announcement_id": aid, "confirm": True})[0]["content"][0]["text"]
    # sans confirm : demande de confirmation, rien publié
    assert call(client, kw, "approve_announcement", {"announcement_id": aid})[1]["confirmation_required"] is True
    with app.app_context():
        assert q1("SELECT status FROM announcements WHERE id=?", (aid,))["status"] == "pending"
    assert call(client, kw, "approve_announcement", {"announcement_id": aid, "confirm": True})[1]["status"] == "published"
    # refus
    aid2 = _ann(app, uid + 100)
    assert call(client, kw, "reject_announcement", {"announcement_id": aid2})[1]["status"] == "draft"
    # sans consentement : jamais publié
    aid3 = _ann(app, uid + 200, consent=0)
    assert "consentement" in call(client, kw, "approve_announcement", {"announcement_id": aid3, "confirm": True})[0]["content"][0]["text"]
    assert call(client, kr, "facebook_share_stats")[1]["annonces"]


def test_integrations_secrets_never_leak(app, client):
    kr, ka = _key(app, "read"), _key(app, "admin:write")
    res, out = call(client, ka, "set_integrations", {"values": {"shortio.api_key": "sk_SECRET", "shortio.domain": "go.x.test"}})
    assert out["confirmation_required"] is True
    res, out = call(client, ka, "set_integrations", {"values": {"shortio.api_key": "sk_SECRET", "shortio.domain": "go.x.test"}, "confirm": True})
    assert out["ok"] is True
    res, out = call(client, kr, "get_integrations")
    assert out["shortio.api_key"] is True and out["shortio.domain"] == "go.x.test" and "sk_SECRET" not in json.dumps(out)
    with app.app_context():
        assert "sk_SECRET" not in " ".join(str(r["detail"]) for r in __import__("afrodate.db", fromlist=["q"]).q("SELECT * FROM audit_log"))
    assert "inconnu" in call(client, ka, "set_integrations", {"values": {"app.secret": "x"}, "confirm": True})[0]["content"][0]["text"]
    # lecture/écriture simple ne suffit pas pour modifier les réglages
    assert "Permission" in call(client, _key(app, "read,write"), "set_integrations", {"values": {}, "confirm": True})[0]["content"][0]["text"]


def test_short_links_tools(app, client, monkeypatch):
    kw = _key(app, "read,write")
    out = call(client, kw, "create_short_link", {"url": "https://afrodate.org/p/abc"})[1]
    assert "/s/" in out["short"]
    assert call(client, kw, "list_short_links")[1][0]["url"] == "https://afrodate.org/p/abc"
    assert "Short.io" in call(client, kw, "test_shortio")[0]["content"][0]["text"]
