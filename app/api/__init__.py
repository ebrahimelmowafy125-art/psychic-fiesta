def register_blueprints(rest_api):
    """`rest_api` is the flask-smorest Api object (NOT the Flask app) so every route lands in Swagger."""
    from . import analyses, areas, auth, changes, chat, health, imagery, notifications, scans, settings, stats, users

    for module in (health, auth, users, areas, imagery, scans, changes, notifications, stats, settings, chat, analyses):
        rest_api.register_blueprint(module.blp)
