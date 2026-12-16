"""Graphiques SVG générés côté serveur (aucun JavaScript : compatible CSP stricte, rapide, imprimable)."""
from html import escape

from markupsafe import Markup

PAL = ["#f51b68", "#43091f", "#e8b49f", "#1fa89a", "#3b82f6", "#f59e0b", "#8b5cf6", "#94a3b8"]


def _nice(mx):
    if mx <= 5:
        return 5
    import math
    e = 10 ** int(math.log10(mx))
    for m in (1, 2, 2.5, 5, 10):
        if mx <= m * e:
            return m * e
    return mx


def line(labels, series, w=900, h=280, fmt=lambda v: f"{v:g}"):
    """Courbes (la première en aire). series = [(nom, valeurs, couleur)]."""
    if not labels:
        return Markup('<p class="muted">Pas encore de données.</p>')
    L, R, T, B = 44, 12, 14, 34
    pw, ph = w - L - R, h - T - B
    mx = _nice(max([max(s[1]) for s in series] + [1]))
    n = len(labels)
    x = lambda i: L + (pw * i / (n - 1) if n > 1 else pw / 2)
    y = lambda v: T + ph - ph * v / mx
    o = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" style="max-width:100%;height:auto">']
    for k in range(5):
        v = mx * k / 4
        o.append(f'<line x1="{L}" x2="{w - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#e9d9de" stroke-width="1"/><text x="{L - 6}" y="{y(v) + 4:.1f}" font-size="11" text-anchor="end" fill="#8a6f78">{fmt(v)}</text>')
    step = max(1, n // 8)
    for i in range(0, n, step):
        o.append(f'<text x="{x(i):.1f}" y="{h - 12}" font-size="11" text-anchor="middle" fill="#8a6f78">{escape(str(labels[i]))}</text>')
    for si, (name, vals, col) in enumerate(series):
        pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals))
        if si == 0 and n > 1:
            o.append(f'<polygon points="{L},{y(0):.1f} {pts} {x(n - 1):.1f},{y(0):.1f}" fill="{col}" opacity=".12"/>')
        o.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>')
        for i, v in enumerate(vals):
            o.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="{3.2 if n < 40 else 6}" fill="{col if n < 40 else "transparent"}"><title>{escape(str(labels[i]))} — {escape(name)} : {fmt(v)}</title></circle>')
    o.append("</svg>")
    legend = "".join(f'<span class="lg"><i style="background:{c}"></i>{escape(nm)}</span>' for nm, _v, c in series)
    return Markup(f'<div class="legend">{legend}</div><div class="sc">' + "".join(o) + "</div>")


def bars(labels, values, w=900, h=240, color="#f51b68"):
    """Histogramme vertical (ex. visites par heure)."""
    if not labels or not any(values):
        return Markup('<p class="muted">Pas encore de données.</p>')
    L, R, T, B = 40, 8, 12, 30
    pw, ph = w - L - R, h - T - B
    mx = _nice(max(values))
    n = len(values)
    bw = pw / n
    o = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" style="max-width:100%;height:auto">']
    for k in range(5):
        v = mx * k / 4
        yy = T + ph - ph * v / mx
        o.append(f'<line x1="{L}" x2="{w - R}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="#e9d9de"/><text x="{L - 6}" y="{yy + 4:.1f}" font-size="11" text-anchor="end" fill="#8a6f78">{v:g}</text>')
    best = max(range(n), key=lambda i: values[i])
    for i, v in enumerate(values):
        bh = ph * v / mx
        o.append(f'<rect x="{L + i * bw + 2:.1f}" y="{T + ph - bh:.1f}" width="{max(bw - 4, 1):.1f}" height="{bh:.1f}" rx="3" fill="{color}" opacity="{1 if i == best else .62}"><title>{escape(str(labels[i]))} : {v}</title></rect>')
        if n <= 24 or i % 2 == 0:
            o.append(f'<text x="{L + i * bw + bw / 2:.1f}" y="{h - 10}" font-size="11" text-anchor="middle" fill="#8a6f78">{escape(str(labels[i]))}</text>')
    o.append("</svg>")
    return Markup('<div class="sc">' + "".join(o) + "</div>")


def donut(parts, size=190):
    """Anneau + légende. parts = [(libellé, valeur)]."""
    tot = sum(v for _l, v in parts)
    if not tot:
        return Markup('<p class="muted">Pas encore de données.</p>')
    r, c = 70, 2 * 3.14159265 * 70
    o = [f'<svg viewBox="0 0 200 200" width="{size}" height="{size}" role="img"><g transform="rotate(-90 100 100)">']
    off = 0
    for i, (lab, v) in enumerate(parts):
        frac = v / tot
        o.append(f'<circle cx="100" cy="100" r="{r}" fill="none" stroke="{PAL[i % len(PAL)]}" stroke-width="30" stroke-dasharray="{frac * c:.2f} {c - frac * c:.2f}" stroke-dashoffset="{-off:.2f}"><title>{escape(lab)} : {v} ({100 * frac:.1f} %)</title></circle>')
        off += frac * c
    o.append(f'</g><text x="100" y="106" text-anchor="middle" font-size="26" font-weight="700" fill="#43091f">{tot}</text></svg>')
    leg = "".join(f'<div class="lgi"><i style="background:{PAL[i % len(PAL)]}"></i>{escape(lab)} <b>{100 * v / tot:.0f} %</b> <span class="muted">({v})</span></div>' for i, (lab, v) in enumerate(parts))
    return Markup(f'<div class="donutrow">{"".join(o)}<div>{leg}</div></div>')


def hbars(rows, color="#f51b68", fmt=lambda v: f"{v}"):
    """Barres horizontales HTML. rows = [(libellé_html_sûr, valeur, détail)]."""
    if not rows:
        return Markup('<p class="muted">Pas encore de données.</p>')
    mx = max(r[1] for r in rows) or 1
    out = []
    for lab, v, sub in rows:
        out.append(f'<div class="hb"><div class="hbl">{lab}</div><div class="hbt"><div class="hbf" style="width:{max(2, 100 * v / mx):.1f}%;background:{color}"></div></div><div class="hbv">{fmt(v)}<span class="muted"> {escape(str(sub))}</span></div></div>')
    return Markup("".join(out))


def heatmap(matrix, days=("Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"), w=900, h=250):
    """Carte de chaleur jour × heure. matrix[7][24]."""
    mx = max(max(r) for r in matrix) or 0
    if not mx:
        return Markup('<p class="muted">Pas encore de données.</p>')
    L, T = 44, 8
    cw, ch = (w - L - 6) / 24, (h - T - 26) / 7
    o = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" style="max-width:100%;height:auto">']
    for d in range(7):
        o.append(f'<text x="{L - 8}" y="{T + d * ch + ch / 2 + 4:.1f}" font-size="11" text-anchor="end" fill="#8a6f78">{days[d]}</text>')
        for hh in range(24):
            v = matrix[d][hh]
            op = 0.06 + 0.94 * v / mx
            o.append(f'<rect x="{L + hh * cw + 1:.1f}" y="{T + d * ch + 1:.1f}" width="{cw - 2:.1f}" height="{ch - 2:.1f}" rx="3" fill="#f51b68" opacity="{op:.2f}"><title>{days[d]} {hh:02d} h : {v}</title></rect>')
    for hh in range(0, 24, 3):
        o.append(f'<text x="{L + hh * cw + cw / 2:.1f}" y="{h - 8}" font-size="11" text-anchor="middle" fill="#8a6f78">{hh:02d} h</text>')
    o.append("</svg>")
    return Markup('<div class="sc">' + "".join(o) + "</div>")
