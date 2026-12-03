from ..extensions import db
from ..models import ChangeStatus, Decision, Review
from .notifications import describe_change, notify_all

REVIEWABLE = (ChangeStatus.NEEDS_REVIEW, ChangeStatus.AUTO_ACCEPTED)


class ReviewError(Exception):
    pass


def apply_review(change, reviewer, decision, note=None):
    """Record a human decision. confirm -> notification, reject -> hidden from map by default."""
    if decision not in Decision.ALL:
        raise ReviewError(f"Unknown decision '{decision}'.")
    if change.status not in REVIEWABLE:
        raise ReviewError(f"Change already {change.status}; only needs_review/auto_accepted can be reviewed.")
    db.session.add(Review(change_id=change.id, reviewer_id=reviewer.id, decision=decision, note=note))
    if decision == Decision.CONFIRM:
        change.status = ChangeStatus.CONFIRMED
        notify_all("change_confirmed", "Confirmed — " + describe_change(change),
                   change_id=change.id, scan_id=change.scan_id)
    else:
        change.status = ChangeStatus.REJECTED
    db.session.commit()
    return change
