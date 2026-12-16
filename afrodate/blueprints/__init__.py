def register_all(app):
    from . import public, auth, me, discover, chat, shop, community, social, admin, api, media, complete, helpdesk
    for m in (public, auth, me, discover, chat, shop, community, social, admin, api, media, complete, helpdesk):
        app.register_blueprint(m.bp)
    app.register_blueprint(api.wh)
    if app.config.get("SIMLAB_ENABLED"):  # le laboratoire n'est même pas enregistré hors environnement de test
        from . import simlab
        app.register_blueprint(simlab.bp)
        app.register_blueprint(simlab.lab)
