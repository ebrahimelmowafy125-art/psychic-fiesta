import threading
import time
from collections import defaultdict, deque

from flask import current_app, request
from flask_jwt_extended import create_access_token, create_refresh_token, jwt_required
from flask_smorest import Blueprint, abort

from ..extensions import db
from ..models import Role, User
from ..schemas import AccessTokenSchema, LoginSchema, RegisterSchema, TokenSchema, UserSchema
from ..security import current_user

blp = Blueprint("auth", __name__, url_prefix="/api/v1/auth", description="Authentication")


_signups = defaultdict(deque)   # ip -> times of recent sign-ups (simple in-memory brake against bots)
_signups_lock = threading.Lock()


def _signup_allowed(ip, limit, window=3600.0):
    now = time.monotonic()
    with _signups_lock:
        q = _signups[ip]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


@blp.route("/register", methods=["POST"])
@blp.doc(security=[])
@blp.arguments(RegisterSchema)
@blp.response(201, TokenSchema)
def register(data):
    """Create an account. It is always a normal `user`; you are signed in straight away."""
    if not current_app.config.get("ALLOW_REGISTRATION", True):
        abort(403, message="Creating accounts is turned off. Ask an admin for an account.")
    if not _signup_allowed(request.remote_addr or "?", current_app.config.get("REGISTER_RATE_PER_HOUR", 10)):
        abort(429, message="Too many accounts created from this network. Please try again later.")
    email = data["email"].strip().lower()
    if data["password"].lower() == email:
        abort(422, message="The password must not be your email address.")
    if db.session.query(User.id).filter(User.email == email).first():
        abort(409, message="An account with this email already exists. Try signing in.")
    user = User(email=email, name=data["name"].strip(), role=Role.USER)
    user.set_password(data["password"])
    db.session.add(user)
    db.session.commit()
    ident = str(user.id)
    return {"access_token": create_access_token(identity=ident), "refresh_token": create_refresh_token(identity=ident), "user": user}


@blp.route("/login", methods=["POST"])
@blp.doc(security=[])
@blp.arguments(LoginSchema)
@blp.response(200, TokenSchema)
def login(data):
    user = db.session.query(User).filter(User.email == data["email"].lower()).one_or_none()
    if user is None or not user.check_password(data["password"]):
        abort(401, message="Invalid email or password.")
    if not user.is_active:
        abort(403, message="This account is disabled.")
    ident = str(user.id)
    return {
        "access_token": create_access_token(identity=ident),
        "refresh_token": create_refresh_token(identity=ident),
        "user": user,
    }


@blp.route("/refresh", methods=["POST"])
@blp.doc(description="Send the **refresh** token as the bearer token.")
@jwt_required(refresh=True)
@blp.response(200, AccessTokenSchema)
def refresh():
    user = current_user()
    if user is None or not user.is_active:
        abort(401, message="Account not found or disabled.")
    return {"access_token": create_access_token(identity=str(user.id))}


@blp.route("/me", methods=["GET"])
@jwt_required()
@blp.response(200, UserSchema)
def me():
    user = current_user()
    if user is None or not user.is_active:
        abort(401, message="Account not found or disabled.")
    return user
