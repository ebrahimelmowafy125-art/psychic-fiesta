from collections import defaultdict
from datetime import timedelta

from flask_smorest import Blueprint
from sqlalchemy import func, select

from ..extensions import db
from ..models import Change, ChangeStatus, Scan, ScanStatus
from ..schemas import StatsQuerySchema, StatsSchema
from ..security import auth

blp = Blueprint("stats", __name__, url_prefix="/api/v1/stats", description="Dashboard statistics")


def _empty():
    return {s: 0 for s in ChangeStatus.ALL}


@blp.route("", methods=["GET"])
@auth()
@blp.arguments(StatsQuerySchema, location="query")
@blp.response(200, StatsSchema)
def stats(args):
    area_id = args.get("area_id")

    def scoped(stmt):
        return stmt.where(Scan.area_id == area_id) if area_id else stmt

    base = select(Change.status, func.count(Change.id)).join(Scan, Scan.id == Change.scan_id)
    totals = _empty()
    totals.update({s: n for s, n in db.session.execute(scoped(base).group_by(Change.status)).all()})

    scans = db.session.scalars(
        scoped(select(Scan).where(Scan.status == ScanStatus.DONE)).order_by(Scan.after_date, Scan.id)
    ).all()
    per_scan_counts = defaultdict(_empty)
    rows = db.session.execute(
        scoped(select(Change.scan_id, Change.status, func.count(Change.id)).join(Scan, Scan.id == Change.scan_id))
        .group_by(Change.scan_id, Change.status)
    ).all()
    for sid, status, n in rows:
        per_scan_counts[sid][status] = n
    per_scan = [
        {"scan_id": s.id, "before_date": s.before_date.isoformat(), "after_date": s.after_date.isoformat(),
         "total": sum(per_scan_counts[s.id].values()), **per_scan_counts[s.id]}
        for s in scans
    ]

    weekly = defaultdict(_empty)
    for sc in scans:  # bucket by the Monday of the week of the later image
        monday = sc.after_date - timedelta(days=sc.after_date.weekday())
        for status, n in per_scan_counts[sc.id].items():
            weekly[monday.isoformat()][status] += n
    per_week = [{"week": w, "total": sum(v.values()), **v} for w, v in sorted(weekly.items())]

    latest = scans[-1] if scans else None
    new_latest = 0
    if latest:
        new_latest = sum(n for s, n in per_scan_counts[latest.id].items() if s != ChangeStatus.REJECTED)
    return {
        "totals": totals,
        "total_changes": sum(totals.values()),
        "pending_review": totals[ChangeStatus.NEEDS_REVIEW],
        "last_scan_date": latest.after_date if latest else None,
        "latest_scan_id": latest.id if latest else None,
        "new_changes_latest_scan": new_latest,
        "per_scan": per_scan,
        "per_week": per_week,
    }
