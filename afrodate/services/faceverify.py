"""Vérification de la photo (niveau 2) : détection de visage locale (OpenCV si installé), empreinte perceptuelle
pour détecter un changement important de photo, et passerelle HTTP optionnelle vers un service spécialisé
(liveness + comparaison de visage) configuré dans l'administration.

Contrat du service externe (à fournir par le prestataire choisi) : POST multipart `selfie` + `profile`,
en-tête Authorization: Bearer <clé>, réponse JSON {"liveness": bool, "match": bool, "score": float}.
Aucune décision automatique n'est prise sans ce service : la détection locale ne fait qu'aider le modérateur."""
import io
import json
import urllib.request
import uuid

from PIL import Image

from ..db import setting


def dhash(img_bytes, size=8):
    im = Image.open(io.BytesIO(img_bytes)).convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(im.getdata())
    bits = 0
    for row in range(size):
        for col in range(size):
            bits = (bits << 1) | (1 if px[row * (size + 1) + col] > px[row * (size + 1) + col + 1] else 0)
    return f"{bits:016x}"


def distance(h1, h2):
    try:
        return bin(int(h1, 16) ^ int(h2, 16)).count("1")
    except (TypeError, ValueError):
        return 64


def faces(img_bytes):
    """Nombre de visages détectés, ou None si OpenCV n'est pas disponible."""
    try:
        import cv2
        import numpy as np
    except Exception:
        return None
    arr = cv2.imdecode(np.frombuffer(img_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        return 0
    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    return int(len(casc.detectMultiScale(arr, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))))


def provider_check(selfie, profile):
    """Appelle le service configuré (faceverify.url / faceverify.key). Retourne un dict ou None."""
    url = setting("faceverify.url")
    if not url or not url.startswith("https://"):
        return None
    b = uuid.uuid4().hex
    body = b""
    for name, data in (("selfie", selfie), ("profile", profile)):
        if data is None:
            continue
        body += (f"--{b}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{name}.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").encode() + data + b"\r\n"
    body += f"--{b}--\r\n".encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}", "Authorization": "Bearer " + (setting("faceverify.key") or "")})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.loads(r.read().decode())
        return {"liveness": bool(j.get("liveness")), "match": bool(j.get("match")), "score": float(j.get("score", 0))}
    except Exception:
        return None


def analyze(selfie, profile):
    """Retourne (note, auto_ok). auto_ok n'est vrai que si le service spécialisé confirme liveness ET correspondance."""
    notes = []
    n = faces(selfie)
    if n is not None:
        notes.append(f"visages détectés sur le selfie : {n}")
        if profile is not None:
            notes.append(f"visages détectés sur la photo de profil : {faces(profile)}")
    r = provider_check(selfie, profile)
    if r:
        notes.append(f"service : liveness={r['liveness']} correspondance={r['match']} score={r['score']:.2f}")
        return " · ".join(notes), r["liveness"] and r["match"]
    notes.append("aucun service de comparaison configuré : relecture humaine")
    return " · ".join(notes), False
