from flask_smorest import Blueprint, abort
from sqlalchemy import select

from ..extensions import db
from ..models import Role, User
from ..schemas import PageArgsSchema, PagedUserSchema, UserCreateSchema, UserSchema, UserUpdateSchema
from ..security import auth, current_user
from ..utils import paginate

blp = Blueprint("users", __name__, url_prefix="/api/v1/users", description="User management (admin)")


@blp.route("", methods=["GET"])
@auth(Role.ADMIN)
@blp.arguments(PageArgsSchema, location="query")
@blp.response(200, PagedUserSchema)
def list_users(args):
    return paginate(select(User).order_by(User.id), args["page"], args["per_page"])


@blp.route("", methods=["POST"])
@auth(Role.ADMIN)
@blp.arguments(UserCreateSchema)
@blp.response(201, UserSchema)
def create_user(data):
    email = data["email"].lower()
    if db.session.query(User.id).filter(User.email == email).first():
        abort(409, message="A user with this email already exists.")
    user = User(email=email, name=data["name"], role=data["role"])
    user.set_password(data["password"])
    db.session.add(user)
    db.session.commit()
    return user


@blp.route("/<int:user_id>", methods=["PATCH"])
@auth(Role.ADMIN)
@blp.arguments(UserUpdateSchema)
@blp.response(200, UserSchema)
def update_user(data, user_id):
    user = db.get_or_404(User, user_id)
    me = current_user()
    if user.id == me.id and (data.get("is_active") is False or data.get("role", user.role) != Role.ADMIN):
        abort(409, message="You cannot disable or demote your own account.")
    if "password" in data:
        user.set_password(data.pop("password"))
    for k, v in data.items():
        setattr(user, k, v)
    db.session.commit()
    return user
