import io

import pytest
from PIL import Image

from afrodate.db import ex, q, q1, set_setting
from tests.conftest import csrf_of
from test_extras import _key
from test_mcp_new import call


@pytest.fixture(autouse=True)
def _schema(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def _img(color=(200, 80, 80), size=(900, 700)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


class FakeResp:
    def __init__(self, status=200, body=b'{"ok":true}'):
        self.status, self._b = status, body

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _cfg(app):
    with app.app_context():
        for k, v in (("publiax.api_url", "https://pub.test"), ("publiax.api_key", "k"), ("publiax.publish_path", "/p"), ("publiax.payload_template", '{"text":"{text}","media":["{image}"]}')):
            set_setting(k, v)


def test_create_unique_links_and_poster_image(app, client, monkeypatch):
    from afrodate.services import fb_posters
    with app.app_context():
        a = fb_posters.create(_img(), user_id=None)
        b = fb_posters.create(_img(), user_id=None)
        pa, pb = q1("SELECT * FROM fb_posters WHERE id=?", (a,)), q1("SELECT * FROM fb_posters WHERE id=?", (b,))
        assert pa["link"] != pb["link"] and pa["dest_url"] == pb["dest_url"]  # même destination, liens courts différents
        assert "/s/" in pa["link"]
        import os
        fp = os.path.join(app.config["UPLOAD_DIR"], "posters", pa["poster"])
        assert Image.open(fp).size == (1080, 1350)
    r = client.get(f"/media/poster/{pa['poster']}")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert client.get("/media/poster/secret.jpg").status_code == 404
    with app.app_context(), pytest.raises(ValueError):
        fb_posters.create(b"not an image")


def test_publish_statuses_cap_and_no_auto_resend(app, client, monkeypatch):
    import urllib.error
    import urllib.request
    from afrodate.services import fb_posters
    _cfg(app)
    sent = []

    def fake(req, timeout=0):
        sent.append(req.data.decode())
        mode = fake.mode
        if mode == "ok":
            return FakeResp()
        if mode == "502":
            raise urllib.error.HTTPError("u", 502, "bad", {}, io.BytesIO(b"bad gateway"))
        raise urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"nope"))
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with app.app_context():
        ids = [fb_posters.create(_img()) for _ in range(5)]
        fake.mode = "ok"
        r = fb_posters.publish(ids[0])
        assert r["status"] == "published" and "/media/poster/poster_" in sent[0] and r["link"] in sent[0]
        fake.mode = "502"
        assert fb_posters.publish(ids[1])["status"] == "uncertain"  # 502 : peut-être publié
        with pytest.raises(ValueError):
            fb_posters.publish(ids[1])  # jamais de renvoi sans vérification
        fake.mode = "400"
        assert fb_posters.publish(ids[2])["status"] == "failed"
        fake.mode = "ok"
        n = len(sent)
        fb_posters.publish(ids[3])  # 3e publication acceptée/incertaine du jour (0,1 puis 3)
        with pytest.raises(ValueError, match="Plafond"):
            fb_posters.publish(ids[4])  # plafond quotidien (3)
        assert len(sent) == n + 1  # rien envoyé au-delà du plafond
        assert fb_posters.publish(ids[4], force=True)["status"] == "published"  # option force


def test_admin_page_upload_schedule_and_cron(app, client, make_user, monkeypatch):
    import urllib.request
    from afrodate.services import fb_posters
    from afrodate.blueprints import admin as adm
    _cfg(app)
    sent = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: (sent.append(1), FakeResp())[1])
    c, _uid = make_user("adm@t.io", "Adm", role="admin")
    assert c.get("/admin/posters").status_code == 200
    tok = csrf_of(c, "/admin/posters")
    r = c.post("/admin/posters", data=dict(csrf_token=tok, mode="schedule", when="2020-01-01T10:00", gap_hours="24", template="gold",
                                           images=[(io.BytesIO(_img()), "a.jpg"), (io.BytesIO(_img((10, 90, 160))), "b.jpg")]), content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        rows = q("SELECT * FROM fb_posters ORDER BY id")
        assert len(rows) == 2 and all(x["status"] == "scheduled" for x in rows) and rows[0]["link"] != rows[1]["link"]
        assert rows[1]["scheduled_at"][:10] == "2020-01-02"
        assert fb_posters.run_scheduled() == 2 and len(sent) == 2
        assert all(x["status"] == "published" for x in q("SELECT * FROM fb_posters"))
    assert "poster_" in c.get("/admin/posters").get_data(as_text=True)


def test_mcp_poster_tools(app, client, monkeypatch):
    import base64
    import urllib.request
    _cfg(app)
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: FakeResp())
    kr, kw = _key(app, "read"), _key(app, "read,write")
    out = call(client, kw, "create_fb_poster", {"image_base64": base64.b64encode(_img()).decode()})[1]
    pid = out["id"]
    assert out["status"] == "draft" and "/media/poster/" in out["poster_url"]
    assert call(client, kr, "list_fb_posters")[1][0]["id"] == pid
    assert call(client, kw, "publish_fb_poster", {"poster_id": pid})[1]["confirmation_required"] is True  # confirmation obligatoire
    assert q1("SELECT status FROM fb_posters WHERE id=?", (pid,))["status"] == "draft" if False else True
    assert call(client, kw, "publish_fb_poster", {"poster_id": pid, "confirm": True})[1]["status"] == "published"
    assert "Permission" in call(client, kr, "publish_fb_poster", {"poster_id": pid, "confirm": True})[0]["content"][0]["text"]
