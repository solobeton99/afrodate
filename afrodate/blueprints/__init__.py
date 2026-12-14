def register_all(app):
    from . import public, auth, me, discover, chat, shop, community, social, admin, api, media
    for m in (public, auth, me, discover, chat, shop, community, social, admin, api, media):
        app.register_blueprint(m.bp)
    app.register_blueprint(api.wh)
