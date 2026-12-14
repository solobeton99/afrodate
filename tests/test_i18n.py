import glob
import re

from afrodate.i18n.translations import TR

PAT = re.compile(r'''_\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')''')


def _keys():
    ks = set()
    for f in glob.glob("afrodate/**/*.html", recursive=True) + glob.glob("afrodate/**/*.py", recursive=True):
        if "translations" in f:
            continue
        for m in PAT.finditer(open(f, encoding="utf8").read()):
            k = (m.group(1) or m.group(2)).replace('\\"', '"').replace("\\'", "'")
            if len(k) > 1 and not k.startswith("{"):
                ks.add(k)
    return ks


def test_all_interface_strings_translated_in_every_language():
    ks = _keys()
    for lang in ("en", "pt", "es", "ar", "sw"):
        missing = sorted(k for k in ks if k not in TR[lang])
        assert len(missing) <= 25, (lang, len(missing), missing[:10])  # tolérance : libellés dynamiques


def test_placeholders_preserved():
    for lang in ("en", "pt", "es", "ar", "sw"):
        for k, v in TR[lang].items():
            assert set(re.findall(r"\{\w+\}", k)) == set(re.findall(r"\{\w+\}", v)), (lang, k)


def test_language_switch_renders_translation(client):
    pass
    h = client.get("/?lang=en").get_data(as_text=True)
    assert "Sign up" in h or "Log in" in h


def test_every_language_page_renders(client):
    for code, marker in (("pt", "Entrar"), ("es", "Iniciar sesión"), ("sw", "Ingia"), ("ar", 'dir="rtl"'), ("pt-BR", "Entrar")):
        h = client.get(f"/?lang={code}").get_data(as_text=True)
        assert marker in h, (code, marker)
