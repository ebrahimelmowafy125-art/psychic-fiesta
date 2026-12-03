"""Runtime-tunable settings: DB value wins, env/config value is the default."""
from flask import current_app

from ..extensions import db
from ..models import Setting

KEYS = {"review_threshold": "REVIEW_THRESHOLD", "min_confidence": "MIN_CONFIDENCE"}


def get_settings() -> dict:
    stored = {s.key: s.value for s in db.session.query(Setting).all()}
    return {k: float(stored.get(k, current_app.config[cfg])) for k, cfg in KEYS.items()}


def update_settings(values: dict) -> dict:
    for key, val in values.items():
        if key not in KEYS:
            continue
        row = db.session.get(Setting, key)
        if row is None:
            db.session.add(Setting(key=key, value=float(val)))
        else:
            row.value = float(val)
    db.session.commit()
    return get_settings()
