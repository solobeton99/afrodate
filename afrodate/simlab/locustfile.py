"""Montée en charge Locust : sessions de personnages synthétiques sur le serveur DE TEST.
Variables : SIMLAB_KEY (clé du laboratoire), SIMLAB_PERSONAS (nombre de personnages disponibles).
Usage direct : locust -f afrodate/simlab/locustfile.py --host http://127.0.0.1:8081 -u 50 -r 10 -t 60s --headless
Palier automatique + arrêt sur saturation : python -m afrodate.simlab.loadtest --host http://127.0.0.1:8081"""
import itertools
import os
import random

from locust import HttpUser, between, task

KEY = os.environ.get("SIMLAB_KEY", "")
N = int(os.environ.get("SIMLAB_PERSONAS", "500"))
_ids = itertools.count(1)


class Persona(HttpUser):
    wait_time = between(0.5, 3)

    def on_start(self):
        self.pid = (next(_ids) - 1) % N + 1
        r = self.client.get(f"/simlab/session/{self.pid}", params={"key": KEY, "json": 1}, name="/simlab/session")
        self.csrf = (r.json() or {}).get("csrf", "") if r.status_code == 200 else ""
        self.uid = (r.json() or {}).get("user_id") if r.status_code == 200 else None
        self.targets = []

    def _post(self, path, name=None, **data):
        return self.client.post(path, data=data, headers={"X-CSRF-Token": self.csrf, "X-Requested-With": "fetch"}, name=name or path, catch_response=True)

    @task(10)
    def discover(self):
        r = self.client.get("/discover", name="/discover")
        if r.status_code == 200:
            import re
            self.targets = list({int(x) for x in re.findall(r"/profile/(\d+)", r.text)})[:20] or self.targets

    @task(8)
    def profile(self):
        if self.targets:
            self.client.get(f"/profile/{random.choice(self.targets)}", name="/profile/<id>")

    @task(4)
    def like(self):
        if self.targets:
            with self._post(f"/like/{random.choice(self.targets)}", name="/like/<id>") as r:
                if r.status_code in (200, 404, 429):  # 429 = limitation attendue
                    r.success()

    @task(5)
    def message(self):
        if self.targets:
            with self._post(f"/messages/{random.choice(self.targets)}", name="/messages/<id> POST", body=random.choice(["Salut !", "Ça va ? 😊", "Belle journée", "Merci pour ton message"])) as r:
                if r.status_code in (200, 400, 404, 429):
                    r.success()

    @task(6)
    def poll(self):
        if self.targets:
            self.client.get(f"/messages/{random.choice(self.targets)}/poll", name="/messages/<id>/poll")

    @task(3)
    def me(self):
        self.client.get("/me", name="/me")

    @task(2)
    def wallet(self):
        self.client.get("/wallet", name="/wallet")
