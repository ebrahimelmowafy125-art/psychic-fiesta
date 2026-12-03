import io
import re
from datetime import timedelta

from flask import send_file
from flask_smorest import Blueprint, abort
from sqlalchemy import select

from ..extensions import db
from ..models import Area, AreaKind, Role, Scan, ScanStage, ScanStatus, utcnow
from ..schemas import (PagedScanSchema, ScanCreateSchema, ScanQuerySchema, ScanRunSchema,
                       ScanSchema, ScanStatusSchema)
from ..security import auth
from ..services.jobs import enqueue_scan
from ..services.scans import ScanRegistrationError, register_scan, resolve_image
from ..utils import paginate

blp = Blueprint("scans", __name__, url_prefix="/api/v1/scans", description="Image pairs (scans) and model runs")


def _enqueue_or_503(scan):
    scan.status, scan.stage, scan.error = ScanStatus.PENDING, ScanStage.QUEUED, None
    db.session.commit()
    try:
        return enqueue_scan(scan.id)
    except Exception:  # e.g. JOBS_BACKEND=celery and Redis is down
        scan.status, scan.stage, scan.error = ScanStatus.FAILED, ScanStage.FAILED, "Job queue unavailable."
        db.session.commit()
        abort(503, message="Job queue unavailable. Is Redis running?")


@blp.route("", methods=["GET"])
@auth()
@blp.arguments(ScanQuerySchema, location="query")
@blp.response(200, PagedScanSchema)
def list_scans(args):
    stmt = select(Scan).order_by(Scan.after_date.desc(), Scan.id.desc())
    if "area_id" in args:
        stmt = stmt.where(Scan.area_id == args["area_id"])
    if "status" in args:
        stmt = stmt.where(Scan.status == args["status"])
    return paginate(stmt, args["page"], args["per_page"])


@blp.route("", methods=["POST"])
@auth()
@blp.arguments(ScanCreateSchema)
@blp.response(201, ScanSchema)
def create_scan(data):
    """Register a before/after pair for a region. With `run=true` the analysis starts immediately.

    Real mode picks Sentinel-2 scenes (by `*_scene_id`, or the nearest low-cloud scene to `*_date`)."""
    area = db.session.get(Area, data["area_id"])
    if area is None:
        abort(404, message="Region not found.")
    if area.kind == AreaKind.DOMAIN and not data.get("before_image"):
        abort(422, message="Select a smaller region inside the monitored zone, not the whole zone.")
    try:
        scan = register_scan(
            area, data.get("before_date"), data.get("after_date"),
            before_image=data.get("before_image"), after_image=data.get("after_image"),
            before_tiles=data.get("before_tiles"), after_tiles=data.get("after_tiles"), bounds=data.get("bounds"),
            before_scene_id=data.get("before_scene_id"), after_scene_id=data.get("after_scene_id"),
            max_cloud=data.get("max_cloud"), window_days=data.get("window_days"),
        )
    except ScanRegistrationError as e:
        abort(e.status, message=str(e))
    if data["run"]:
        _enqueue_or_503(scan)
    return scan


@blp.route("/<int:scan_id>", methods=["GET"])
@auth()
@blp.response(200, ScanSchema)
def get_scan(scan_id):
    return db.get_or_404(Scan, scan_id)


@blp.route("/<int:scan_id>/run", methods=["POST"])
@auth()
@blp.response(202, ScanRunSchema)
def run_scan(scan_id):
    """Start (or re-run) the analysis. Poll GET /scans/{id}/status for progress."""
    scan = db.get_or_404(Scan, scan_id)
    stuck = scan.started_at and utcnow() - scan.started_at > timedelta(minutes=15)  # job lost in a restart
    if scan.status == ScanStatus.PROCESSING and not stuck:
        abort(409, message="This scan is already being processed.")
    task_id = _enqueue_or_503(scan)
    return {"scan_id": scan.id, "status": "queued", "task_id": task_id}


@blp.route("/<int:scan_id>/status", methods=["GET"])
@auth()
@blp.response(200, ScanStatusSchema)
def scan_status(scan_id):
    db.session.expire_all()
    return db.get_or_404(Scan, scan_id)


@blp.route("/<int:scan_id>/images/<kind>", methods=["GET"])
@auth()
@blp.doc(
    summary="RGB preview PNG (before|after)",
    responses={200: {"description": "PNG image", "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}},
)
def scan_image(scan_id, kind):
    if kind not in ("before", "after"):
        abort(404, message="kind must be 'before' or 'after'.")
    scan = db.get_or_404(Scan, scan_id)
    rel = scan.before_image_path if kind == "before" else scan.after_image_path
    try:
        path = resolve_image(rel)
    except ScanRegistrationError:
        abort(404, message="Image not available.")
    try:
        return send_file(path, mimetype="image/png", max_age=3600, conditional=True)
    except FileNotFoundError:
        abort(404, message="Image file is not available yet.")


@blp.route("/<int:scan_id>/report.pdf", methods=["GET"])
@auth()
@blp.doc(
    summary="PDF report of a finished analysis",
    responses={200: {"description": "PDF file", "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}}},
)
def scan_report(scan_id):
    """Summary, before/after images, a map of the changes and a table - ready to print or send."""
    from ..services.report import render_pdf, scan_report_data

    scan = db.get_or_404(Scan, scan_id)
    if scan.status != ScanStatus.DONE:
        abort(409, message="The analysis is not finished yet.")
    pdf = render_pdf(scan_report_data(scan))
    name = re.sub(r"[^A-Za-z0-9]+", "-", scan.area.name).strip("-") or "region"
    return send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                     download_name=f"EarthSignal-{name}-{scan.after_date.isoformat()}.pdf")
