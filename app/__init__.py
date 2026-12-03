import os

from flask import Flask, jsonify
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException

from .config import Config
# NOTE: imported as rest_api because `from .api import ...` below would otherwise shadow the name `api`
from .extensions import api as rest_api, celery, cors, db, jwt, migrate


def _err(code, status, message):
    return jsonify({"code": code, "status": status, "message": message}), code


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)

    db.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(os.path.dirname(app.root_path), "migrations"))
    cors.init_app(app, resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]}})
    jwt.init_app(app)
    rest_api.init_app(app)

    # Celery: broker config + a handle to the Flask app so tasks can open an app context.
    celery.conf.update(
        broker_url=app.config["REDIS_URL"],
        result_backend=app.config["REDIS_URL"],
        task_always_eager=app.config["CELERY_TASK_ALWAYS_EAGER"],
        task_eager_propagates=False,
        task_track_started=True,
    )
    celery.flask_app = app

    _register_jwt_callbacks()

    from .api import register_blueprints

    register_blueprints(rest_api)

    from .cli import register_cli

    register_cli(app)

    @app.errorhandler(IntegrityError)
    def _integrity(_e):
        db.session.rollback()
        return _err(409, "Conflict", "The request conflicts with existing data.")

    @app.errorhandler(Exception)
    def _unexpected(e):
        if isinstance(e, HTTPException):
            return e
        app.logger.exception("Unhandled error")
        db.session.rollback()
        return _err(500, "Internal Server Error", "Unexpected server error.")

    return app


def _register_jwt_callbacks():
    @jwt.unauthorized_loader
    def _missing(reason):
        return _err(401, "Unauthorized", reason)

    @jwt.invalid_token_loader
    def _invalid(reason):
        return _err(401, "Unauthorized", f"Invalid token: {reason}")

    @jwt.expired_token_loader
    def _expired(_header, _payload):
        return _err(401, "Unauthorized", "Token has expired.")
