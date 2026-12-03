from flask_smorest import Blueprint
from sqlalchemy import func, select, update

from ..extensions import db
from ..models import Notification
from ..schemas import NotificationQuerySchema, NotificationSchema, PagedNotificationSchema
from ..security import auth, current_user
from ..utils import paginate

blp = Blueprint("notifications", __name__, url_prefix="/api/v1/notifications", description="In-app notifications")


@blp.route("", methods=["GET"])
@auth()
@blp.arguments(NotificationQuerySchema, location="query")
@blp.response(200, PagedNotificationSchema)
def list_notifications(args):
    uid = current_user().id
    stmt = select(Notification).where(Notification.user_id == uid)
    if args["unread_only"]:
        stmt = stmt.where(Notification.is_read.is_(False))
    unread = db.session.scalar(
        select(func.count(Notification.id)).where(Notification.user_id == uid, Notification.is_read.is_(False))
    )
    return paginate(stmt.order_by(Notification.created_at.desc(), Notification.id.desc()),
                    args["page"], args["per_page"], unread_count=unread)


@blp.route("/<int:notification_id>/read", methods=["POST"])
@auth()
@blp.response(200, NotificationSchema)
def mark_read(notification_id):
    n = db.get_or_404(Notification, notification_id)
    if n.user_id != current_user().id:
        from flask_smorest import abort
        abort(404, message="Notification not found.")  # do not reveal other users' ids
    n.is_read = True
    db.session.commit()
    return n


@blp.route("/read-all", methods=["POST"])
@auth()
@blp.response(204)
def mark_all_read():
    db.session.execute(update(Notification).where(
        Notification.user_id == current_user().id, Notification.is_read.is_(False)).values(is_read=True))
    db.session.commit()
