from .extensions import db
from .geo_types import DB_IS_POSTGRES


def init_db(app, log=print):
    """SQLite: create tables. PostgreSQL/PostGIS: run Alembic migrations. Then seed demo data if empty."""
    with app.app_context():
        if DB_IS_POSTGRES:
            from flask_migrate import upgrade

            upgrade()
        else:
            db.create_all()
        # accounts created before the roles were simplified (viewer / reviewer) are plain users now
        from sqlalchemy import text

        try:
            db.session.execute(text("UPDATE users SET role = 'user' WHERE role IN ('viewer', 'reviewer')"))
            db.session.commit()
        except Exception:  # noqa: BLE001 - never block start-up on this
            db.session.rollback()
        if app.config["SEED_ON_START"]:
            from .seed import run_seed

            run_seed(if_empty=True, log=log)

        if app.config.get("ANALYSES_AUTO_IMPORT"):
            from .services.analysis_store import AnalysisStore

            try:
                new = AnalysisStore(app.config["ANALYSES_DIR"]).import_all(app.config["PACKAGED_ANALYSES_DIR"])
                if new:
                    log(f"Imported delivered analyses: {', '.join(new)}")
            except Exception as e:  # noqa: BLE001 - never block start-up on this
                log(f"Could not import delivered analyses: {e}")
