"""Mise en forme des articles de blog : Markdown simplifié -> HTML propre (sans ###, ***), thèmes d'illustration, temps de lecture."""
import html
import re

THEMES = [  # (fichier, mots-clés dans le slug ou le titre)
    ("phone", ("communic", "text", "message", "messag", "online", "chemistry", "réseaux", "reseaux", "social", "pause", "conversation", "mensaje")),
    ("trust", ("trust", "confiance", "honest", "honnêt", "honnet", "intention", "promise", "promess", "pace", "rythme", "gradual", "false hope", "mutual", "one-sided")),
    ("family", ("parent", "famil", "children", "enfant")),
    ("money", ("money", "argent", "budget", "obligation")),
    ("distance", ("distance", "travel", "visit", "relocat", "diaspora", "abroad", "stay", "location", "tchad", "interculturel", "intercultural", "short stay")),
    ("privacy", ("privacy", "vie priv", "privée", "safety", "sécur", "photo", "consent")),
    ("career", ("career", "carrière", "work", "travail", "études", "ambition", "schedule", "busy", "disponib")),
    ("mature", ("after 40", "age", "âge", "mature", "breakup", "return to meeting", "long relationship")),
    ("difference", ("belief", "religion", "culture", "cliché", "difference", "differences", "language", "values", "country")),
    ("compliment", ("compliment", "respect", "boundar")),
    ("noalcohol", ("alcohol", "drink")),
    ("access", ("access", "disab", "handicap")),
]
DEFAULT_THEME = "talk"


def theme_for(slug, title):
    s = f"{slug} {title}".lower()
    for name, kws in THEMES:
        if any(k in s for k in kws):
            return name
    return DEFAULT_THEME


def _inline(t):
    t = html.escape(t, quote=False)
    t = re.sub(r"\*\*\*(.+?)\*\*\*", r"<strong><em>\1</em></strong>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"__(.+?)__", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+|/[^)\s]*)\)", r'<a href="\2" rel="noopener">\1</a>', t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    return t.replace("*", "").replace("#", "") if re.search(r"[*#]{2,}", t) else t


def to_blocks(body, title=""):
    """Renvoie une liste de blocs HTML (h2, h3, p, ul, ol, blockquote)."""
    lines = (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks, para, lst, kind = [], [], [], None

    def flush_p():
        nonlocal para
        if para:
            blocks.append("<p>" + _inline(" ".join(para)) + "</p>")
            para = []

    def flush_l():
        nonlocal lst, kind
        if lst:
            tag = "ol" if kind == "ol" else "ul"
            blocks.append(f"<{tag}>" + "".join(f"<li>{_inline(i)}</li>" for i in lst) + f"</{tag}>")
            lst, kind = [], None

    first_h1 = True
    for raw in lines:
        s = raw.strip()
        if not s:
            flush_p(); flush_l(); continue
        if re.fullmatch(r"[-*_=]{3,}", s):
            flush_p(); flush_l(); continue
        m = re.match(r"^(#{1,6})\s*(.+?)\s*#*$", s)
        if m:
            flush_p(); flush_l()
            text = m.group(2).strip("* ")
            lvl = len(m.group(1))
            if lvl == 1 and (first_h1 and text.lower().strip() == (title or "").lower().strip() or lvl == 1 and first_h1):
                first_h1 = False
                if text.lower().strip() == (title or "").lower().strip():
                    continue
            blocks.append(f"<h2>{_inline(text)}</h2>" if lvl <= 3 else f"<h3>{_inline(text)}</h3>")
            continue
        m = re.match(r"^(?:[-*•]\s+)(.+)$", s)
        m2 = re.match(r"^\d+[.)]\s+(.+)$", s)
        if m or m2:
            flush_p()
            k = "ul" if m else "ol"
            if kind and kind != k:
                flush_l()
            kind = k
            lst.append((m or m2).group(1))
            continue
        if s.startswith(">"):
            flush_p(); flush_l()
            blocks.append("<blockquote>" + _inline(s.lstrip("> ").strip()) + "</blockquote>")
            continue
        # titre en gras seul sur sa ligne : **Titre** -> h3
        m = re.fullmatch(r"\*\*(.{3,90}?)\*\*:?", s)
        if m and not para:
            flush_l()
            blocks.append(f"<h3>{_inline(m.group(1))}</h3>")
            continue
        flush_l()
        para.append(s)
    flush_p(); flush_l()
    return blocks


def reading_minutes(body):
    return max(1, round(len((body or "").split()) / 200))


def render(body, title=""):
    """(blocs HTML, minutes de lecture)."""
    return to_blocks(body, title), reading_minutes(body)
