from flask_smorest import Blueprint, abort
from sqlalchemy import select

from ..extensions import db
from ..models import Change, ChangeStatus, Role, Scan
from ..schemas import (ChangeDetailSchema, ChangeListQuerySchema, FeatureCollectionSchema,
                       PageArgsSchema, PagedChangeSchema, ReviewCreateSchema, ScanChangesQuerySchema)
from ..security import auth, current_user
from ..services.review import ReviewError, apply_review
from ..utils import paginate, parse_bbox, parse_csv_choice
from shapely.geometry import mapping

from ..geo_types import decode

blp = Blueprint("changes", __name__, url_prefix="/api/v1", description="Detected changes and the human review flow")


def to_feature(c):
    return {
        "type": "Feature",
        "id": c.id,
        "geometry": mapping(decode(c.geometry)),
        "properties": {
            "id": c.id, "scan_id": c.scan_id, "area_id": c.scan.area_id, "status": c.status,
            "confidence": c.confidence, "area_m2": c.area_m2,
            "before_date": c.scan.before_date.isoformat(), "after_date": c.scan.after_date.isoformat(),
            "created_at": c.created_at.isoformat(),
        },
    }


def apply_filters(stmt, args):
    statuses = parse_csv_choice(args.get("status"), ChangeStatus.ALL, "status")
    if statuses:
        stmt = stmt.where(Change.status.in_(statuses))
    if "min_confidence" in args:
        stmt = stmt.where(Change.confidence >= args["min_confidence"])
    if "max_confidence" in args:
        stmt = stmt.where(Change.confidence <= args["max_confidence"])
    bbox = parse_bbox(args.get("bbox"))
    if bbox:
        minx, miny, maxx, maxy = bbox  # envelope-intersects test on the stored bbox columns
        stmt = stmt.where(Change.maxx >= minx, Change.minx <= maxx, Change.maxy >= miny, Change.miny <= maxy)
    return stmt, statuses


@blp.route("/scans/<int:scan_id>/changes", methods=["GET"])
@auth()
@blp.arguments(ScanChangesQuerySchema, location="query")
@blp.response(200, FeatureCollectionSchema)
def scan_changes(args, scan_id):
    """GeoJSON FeatureCollection. Rejected changes are hidden unless `include_rejected` or `status` asks for them."""
    db.get_or_404(Scan, scan_id)
    stmt, statuses = apply_filters(select(Change).where(Change.scan_id == scan_id), args)
    if not statuses and not args["include_rejected"]:
        stmt = stmt.where(Change.status != ChangeStatus.REJECTED)
    rows = db.session.scalars(stmt.order_by(Change.confidence.desc()).limit(args["limit"])).all()
    return {"type": "FeatureCollection", "features": [to_feature(c) for c in rows], "meta": {"count": len(rows)}}


@blp.route("/changes", methods=["GET"])
@auth()
@blp.arguments(ChangeListQuerySchema, location="query")
@blp.response(200, PagedChangeSchema)
def list_changes(args):
    stmt = select(Change).join(Scan, Scan.id == Change.scan_id)
    stmt, _ = apply_filters(stmt, args)
    if "scan_id" in args:
        stmt = stmt.where(Change.scan_id == args["scan_id"])
    if "area_id" in args:
        stmt = stmt.where(Scan.area_id == args["area_id"])
    col = {"after_date": Scan.after_date}.get(args["sort"]) or getattr(Change, args["sort"])
    stmt = stmt.order_by(col.asc() if args["order"] == "asc" else col.desc(), Change.id.desc())
    return paginate(stmt, args["page"], args["per_page"])


@blp.route("/changes/<int:change_id>", methods=["GET"])
@auth()
@blp.response(200, ChangeDetailSchema)
def get_change(change_id):
    return db.get_or_404(Change, change_id)


@blp.route("/review/queue", methods=["GET"])
@auth()
@blp.arguments(PageArgsSchema, location="query")
@blp.response(200, PagedChangeSchema)
def review_queue(args):
    """Changes waiting for a human decision: newest scan first, then highest confidence first."""
    stmt = (
        select(Change).join(Scan, Scan.id == Change.scan_id)
        .where(Change.status == ChangeStatus.NEEDS_REVIEW)
        .order_by(Scan.after_date.desc(), Change.confidence.desc(), Change.id)
    )
    return paginate(stmt, args["page"], args["per_page"])


@blp.route("/changes/<int:change_id>/review", methods=["POST"])
@auth()
@blp.arguments(ReviewCreateSchema)
@blp.response(200, ChangeDetailSchema)
def review_change(data, change_id):
    change = db.session.execute(select(Change).where(Change.id == change_id).with_for_update()).scalar_one_or_none()
    if change is None:
        abort(404, message="Change not found.")
    try:
        return apply_review(change, current_user(), data["decision"], data["note"])
    except ReviewError as e:
        db.session.rollback()
        abort(409, message=str(e))
