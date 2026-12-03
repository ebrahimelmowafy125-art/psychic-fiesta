from functools import wraps

from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from flask_smorest import abort

from .extensions import db
from .models import User


def current_user():
    uid = get_jwt_identity()
    return db.session.get(User, int(uid)) if uid is not None else None


def auth(*roles):
    """Require a valid access token; optionally restrict to the given roles.

    The user is re-read from the DB on each request, so role changes and
    deactivation take effect immediately.
    """

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            verify_jwt_in_request()
            user = current_user()
            if user is None or not user.is_active:
                abort(401, message="Account not found or disabled.")
            if roles and user.role not in roles:
                abort(403, message=f"Requires role: {', '.join(roles)}.")
            return fn(*args, **kwargs)

        return wrapper

    return decorator
