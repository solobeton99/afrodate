"""Pré-analyse des photos : ne décide JAMAIS seule (sauf refus automatique optionnel via un service externe).
- Local : part de pixels « teinte de peau » (YCbCr) → score 0-100 pour trier la file des modérateurs.
- Service externe optionnel (réglages nsfw.api_url / nsfw.api_key) : POST multipart `image`, Bearer ;
  réponse JSON {"score": 0-100}. Aucun fournisseur n'est inventé : sans réglage, seul le score local est utilisé."""
import io
import json
import urllib.request
import uuid

from PIL import Image

from ..db import setting


def skin_ratio(data):
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((128, 128))
    ycc = im.convert("YCbCr")
    px = list(ycc.getdata())
    if not px:
        return 0.0
    hit = sum(1 for _y, cb, cr in px if 77 <= cb <= 127 and 133 <= cr <= 173 and _y > 40)
    return hit / len(px)


def local_score(data):
    """0-100. Les portraits de peaux foncées et claires sont tous couverts par la plage YCbCr ; un portrait normal
    reste ~15-35 %. Au-delà, l'image est surtout de la peau : à regarder en priorité (ce n'est qu'un tri)."""
    r = skin_ratio(data)
    return int(max(0, min(100, (r - 0.30) / 0.45 * 100)))


def external_score(data):
    url, key = setting("nsfw.api_url", ""), setting("nsfw.api_key", "")
    if not url.startswith("https://") or not key:
        return None
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"i.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    try:
        req = urllib.request.Request(url, data=body, headers={"Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + b})
        with urllib.request.urlopen(req, timeout=8) as r:  # noqa: S310
            return int(float(json.loads(r.read().decode()).get("score", 0)))
    except Exception:  # noqa
        return None


def score(data):
    ext = external_score(data)
    loc = local_score(data)
    return max(loc, ext) if ext is not None else loc
