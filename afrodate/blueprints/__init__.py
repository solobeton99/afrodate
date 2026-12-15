def register_all(app):
    from . import public, auth, me, discover, chat, shop, community, social, admin, api, media, complete
    for m in (public, auth, me, discover, chat, shop, community, social, admin, api, media, complete):
        app.register_blueprint(m.bp)
    app.register_blueprint(api.wh)
