from ..extensions import db
from ..models import Notification, User


def notify_all(type_, message, change_id=None, scan_id=None):
    """One notification per active user."""
    users = db.session.query(User.id).filter(User.is_active.is_(True)).all()
    for (uid,) in users:
        db.session.add(
            Notification(user_id=uid, type=type_, message=message[:500], change_id=change_id, scan_id=scan_id)
        )


def describe_change(change) -> str:
    return (
        f"Change #{change.id} in {change.scan.area.name}: {change.area_m2:,.0f} m², "
        f"confidence {change.confidence:.0%}"
    )
