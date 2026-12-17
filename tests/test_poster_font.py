import os

from afrodate.services import fb_posters


def test_bundled_font_works_without_system_fonts(monkeypatch):
    real = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: False if str(p).startswith(("/usr/share/fonts", "/Library/Fonts")) else real(p))
    f = fb_posters._font(92)
    assert f.path == fb_posters.FONT_FILE and f.size == 92
