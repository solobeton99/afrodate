"""Commandes : flask --app afrodate simlab <commande>. Toutes exigent le garde-fou environnement de test."""
import json
import sys

import click


def register(app):
    @app.cli.group("simlab")
    def simlab():
        """Simulation Lab AfroDate (environnement de test uniquement)."""

    def _prep():
        from .. import ensure_schema
        from . import guard
        ensure_schema(app)
        pb = guard.problems(app)
        if pb:
            for p in pb:
                click.echo("🛑 " + p, err=True)
            sys.exit(2)

    @simlab.command("check")
    def check():
        """Vérifie les garde-fous (échec = code 2)."""
        _prep()
        click.echo("Garde-fous OK : environnement de test, bac à sable, aucun e-mail/SMS réel.")

    @simlab.command("create")
    @click.option("--name", default="Campagne SimLab")
    @click.option("--n", default=500)
    @click.option("--days", default=7.0)
    @click.option("--seed", default=None, type=int)
    @click.option("--concurrency", default=4)
    @click.option("--budget", default=5.0)
    @click.option("--daily-budget", default=1.0)
    @click.option("--llm/--no-llm", default=False)
    @click.option("--mode", default="accelerated", type=click.Choice(["accelerated", "realtime"]))
    def create(name, n, days, seed, concurrency, budget, daily_budget, llm, mode):
        """Crée une campagne (brouillon) et génère ses profils."""
        _prep()
        from . import engine, generator
        with app.app_context():
            engine.prepare_environment()
            cid = engine.create_campaign(name, seed=seed, n=n, days=days, concurrency=concurrency, budget_usd=budget, daily_budget_usd=daily_budget, llm=llm, mode=mode)
            generator.generate(cid)
            click.echo(f"Campagne {cid} : {engine.campaign(cid)['note']} (état {engine.campaign(cid)['status']}, seed {engine.campaign(cid)['seed']})")

    @simlab.command("generate")
    @click.argument("cid", type=int)
    @click.option("--limit", default=None, type=int)
    def generate(cid, limit):
        """Génère ou REPREND les profils d'une campagne (idempotent)."""
        _prep()
        from . import generator, engine
        with app.app_context():
            engine.prepare_environment()
            generator.generate(cid, limit)
            click.echo(engine.campaign(cid)["note"])

    @simlab.command("run")
    @click.argument("cid", type=int)
    @click.option("--steps", default=None, type=int, help="Nombre de pas de simulation (défaut : jusqu'à la fin de la durée)")
    @click.option("--force", is_flag=True, help="Urgence : exécute même si la campagne est en pause (jamais si l'interrupteur global est actif)")
    def run(cid, steps, force):
        """Exécute la simulation en mode accéléré (pas de simulation)."""
        _prep()
        from datetime import timedelta
        from . import engine
        with app.app_context():
            engine.prepare_environment()
            c = engine.campaign(cid)
            cfg = json.loads(c["config"])
            if c["status"] in ("ready", "paused", "error"):
                engine.transition(cid, "running")
            if "sim_start" not in cfg:
                cfg["sim_start"] = c["sim_clock"]
                from ..db import ex
                ex("UPDATE sim_campaigns SET config=? WHERE id=?", (json.dumps(cfg), cid))
            total = int(float(cfg.get("days", 1)) * 1440 / float(cfg.get("step_minutes", 60)))
        n = 0
        while steps is None or n < steps:
            with app.app_context():
                c = engine.campaign(cid)
                if c["status"] != "running" and not force:
                    click.echo(f"Campagne {engine.STATES.get(c['status'])} : arrêt.")
                    break
                if n >= total and steps is None:
                    engine.transition(cid, "done", note="durée simulée atteinte")
                    break
                if engine.llm_stop(cid, cfg):
                    engine.transition(cid, "paused", note="budget IA atteint : arrêt automatique")
                    click.echo("Budget IA atteint : pause automatique.")
                    break
            if force:
                app.config["_SIMLAB_FORCE"] = True
            r = engine.tick(app, cid)
            n += 1
            click.echo(f"pas {n}/{total} : {r['planned']} planifiées, {r['executed']} exécutées, horloge {r['clock']}")

    @simlab.command("stop")
    @click.argument("cid", type=int)
    def stop(cid):
        """Arrêt d'urgence : annule les tâches en attente et bloque toute nouvelle action."""
        _prep()
        from . import engine
        with app.app_context():
            click.echo(f"{engine.emergency_stop(cid)} tâche(s) annulée(s).")

    @simlab.command("scenarios")
    @click.argument("cid", type=int)
    def scenarios_cmd(cid):
        """Exécute les scénarios fonctionnels et financiers (résultats réels)."""
        _prep()
        from . import scenarios
        with app.app_context():
            for name, st, detail, ms in scenarios.run_all(app, cid):
                click.echo(f"[{st:8}] {name} ({ms} ms) — {detail}")

    @simlab.command("report")
    @click.argument("cid", type=int)
    @click.option("--format", "fmt", default="md", type=click.Choice(["md", "json"]))
    def report(cid, fmt):
        _prep()
        from . import reports
        with app.app_context():
            click.echo(reports.markdown(cid) if fmt == "md" else json.dumps(reports.summary(cid), ensure_ascii=False, indent=2, default=str))

    @simlab.command("clean")
    @click.argument("cid", type=int)
    @click.option("--confirm", default="", help='Tapez exactement "NETTOYER <id>"')
    def clean(cid, confirm):
        """Aperçu (sans --confirm) puis suppression par identifiant de campagne."""
        _prep()
        from . import cleanup
        with app.app_context():
            if not confirm:
                click.echo(json.dumps(cleanup.plan(cid), indent=2))
                click.echo(f'Pour supprimer : --confirm "NETTOYER {cid}"')
                return
            click.echo(json.dumps(cleanup.run(cid, confirm), indent=2, default=str))
