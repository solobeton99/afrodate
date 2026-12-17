import io
import json
import urllib.error
import urllib.request

import pytest

from afrodate.db import set_setting
from tests.conftest import csrf_of


class _Resp:
    status = 200

    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


OK = json.dumps({"ok": True, "destinations": [{"id": "spc_1", "name": "Afrodate.org"}]}).encode()


@pytest.mark.parametrize("answer,expected", [
    (OK, "Afrodate.org"),
    (401, "refus"),
    (404, "inattendue"),
    (b"<html>accueil</html>", "inattendue"),
])
def test_publiax_key_check(app, make_user, monkeypatch, answer, expected):
    c, _ = make_user("adm@t.io", "Adm", role="admin")
    with app.test_request_context():
        set_setting("publiax.api_url", "https://p.test")
        set_setting("publiax.api_key", "k", secret=True)
        set_setting("publiax.publish_path", "/api/v1/publish")
    seen = []

    def fake(req, timeout=0):
        seen.append((req.get_method(), req.full_url))
        if isinstance(answer, int):
            raise urllib.error.HTTPError(req.full_url, answer, "x", {}, io.BytesIO())
        return _Resp(answer)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    tok = csrf_of(c, "/admin/integrations")
    c.post("/admin/integrations/test/publiax", data={"csrf_token": tok})
    assert seen == [("GET", "https://p.test/api/v1/publish")]
    with c.session_transaction() as s:
        msgs = " ".join(m for _, m in s.get("_flashes", []))
    assert expected in msgs
