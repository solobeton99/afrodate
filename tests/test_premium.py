from afrodate import create_app
from afrodate.db import ex, q1, setting, set_setting
from afrodate.services import features, wallet
from afrodate.services.astro import sign_of, zodiac
import pytest
from conftest import csrf_of
from test_extras import _key
from test_mcp_new import call


@pytest.fixture(autouse=True)
def _schema(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def test_sign():
    assert sign_of("1995-04-12")[0] == "Bélier"
    assert sign_of("1992-12-25")[0] == "Capricorne"
    assert sign_of("1988-08-23")[0] == "Vierge"
    assert zodiac("x") is None


def test_free_until_threshold(app):
    with app.app_context():
        set_setting("premium.force", "auto"); set_setting("premium.activated_at", ""); set_setting("premium.threshold", "1000")
        st = features.status()
        assert not st["active"] and st["threshold"] == 1000
        u = {"id": 1, "role": "user", "premium_tier": None, "premium_until": None}
        assert features.entitlement(u, "astro_full", 5)["state"] == "free"
        set_setting("premium.force", "on")
        e = features.entitlement(u, "astro_full", 5)
        assert e["state"] == "locked" and e["price_xaf"] == 500 and e["coins"] == 100
        set_setting("premium.force", "off")
        assert features.allowed(u, "astro_full", 5)


def test_threshold_reached_is_sticky(app):
    with app.app_context():
        set_setting("premium.force", "auto"); set_setting("premium.activated_at", ""); set_setting("premium.threshold", "1")
        n = features.real_users()
        set_setting("premium.threshold", str(max(1, n)))
        assert features.status()["active"] or n == 0
        set_setting("premium.threshold", "1000")
        if n:
            assert features.status()["active"]
        set_setting("premium.force", "auto"); set_setting("premium.activated_at", ""); set_setting("premium.threshold", "1000")


def test_mcp_premium(app):
    c = app.test_client(); k = _key(app, "read,admin:write")
    with app.app_context():
        res, r = call(c, k, "premium_status", {})
        assert r["threshold"] == 1000 and r["active"] is False


def test_locked_page_and_unlock(app, make_user):
    from afrodate.services.wallet import grant_promo
    a, aid = make_user("a1@x.io", "A", birth="1993-03-28")
    b, bid = make_user("b1@x.io", "B", gender="woman", seeking="man", birth="1995-08-10")
    with app.app_context():
        set_setting("premium.force", "on")
    r = a.get(f"/play/compat/{bid}")
    assert r.status_code == 200 and b"100 AfroCoins" in r.data and b"D\xc3\xa9bloquer" in r.data
    r = a.post(f"/features/astro_full/unlock/{bid}", data={"next": f"/play/compat/{bid}", "csrf_token": csrf_of(a, f"/play/compat/{bid}")}, follow_redirects=False)
    assert r.status_code == 302 and "/wallet" in r.headers["Location"]  # pas de solde
    with app.app_context():
        grant_promo(aid, 150, "test", 1, "t-unlock")
    a.post(f"/features/astro_full/unlock/{bid}", data={"next": f"/play/compat/{bid}", "csrf_token": csrf_of(a, f"/play/compat/{bid}")})
    r = a.get(f"/play/compat/{bid}")
    assert b"%" in r.data and b"100 AfroCoins" not in r.data
    with app.app_context():
        assert q1("SELECT 1 FROM feature_unlocks WHERE user_id=? AND target_id=?", (aid, bid))
        set_setting("premium.force", "auto")
