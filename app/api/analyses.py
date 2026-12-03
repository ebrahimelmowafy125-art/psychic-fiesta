"""EarthSignal analysis API (mirrors docs/API_CONTRACT.md of the AI track, served by this backend with login).

Every path lives under /api/v1 and needs a bearer token, like the rest of the app.
"""
import io
import os
import re
from datetime import date

from flask import current_app, send_file
from flask_smorest import Blueprint, abort
from marshmallow import Schema, ValidationError, fields, validate, validates_schema
from shapely.geometry import shape

from ..security import auth, current_user
from ..services import analysis_runner
from ..services.analysis_store import AnalysisStore, StoreError

blp = Blueprint("analyses", __name__, url_prefix="/api/v1", description="Change analyses: results, regions, review, ledger, model info")

_RANGE = re.compile(r"^(\d{4}-\d{2}-\d{2})/(\d{4}-\d{2}-\d{2})$")
_MIME = {"png": "image/png", "tif": "image/tiff", "json": "application/json", "geojson": "application/geo+json"}


def store():
    s = current_app.extensions.get("analysis_store")
    root = current_app.config["ANALYSES_DIR"]
    if s is None or s.root != os.path.abspath(root):
        s = AnalysisStore(root)
        current_app.extensions["analysis_store"] = s
    return s


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except StoreError as e:
        abort(e.code, message=str(e))


def _csv(value):
    return {v.strip() for v in value.split(",") if v.strip()} if value else None


# ------------------------------------------------------------------------------------------------ schemas
def _parse_range(value):
    m = _RANGE.match(value or "")
    if not m:
        raise ValidationError("Use 'YYYY-MM-DD/YYYY-MM-DD'.")
    try:
        a, b = date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
    except ValueError:
        raise ValidationError("Not a real calendar date.")
    if a > b:
        raise ValidationError("Range start is after its end.")
    return a, b


class AnalysisCreateSchema(Schema):
    aoi = fields.Dict(required=True, metadata={"description": "GeoJSON Polygon/MultiPolygon (or a Feature of one) in EPSG:4326"})
    before = fields.Str(required=True, metadata={"example": "2019-01-01/2019-03-31"})
    after = fields.Str(required=True, metadata={"example": "2026-01-01/2026-03-31"})
    aoi_id = fields.Str(load_default=None, validate=validate.Length(max=64))
    aoi_name = fields.Str(load_default=None, validate=validate.Length(max=200))
    coastal = fields.Bool(load_default=False)
    parcels = fields.Dict(load_default=None, metadata={"description": "Optional FeatureCollection of fields/farms"})
    max_cloud = fields.Float(load_default=30, validate=validate.Range(min=0, max=100))
    mc_samples = fields.Int(load_default=4, validate=validate.Range(min=1, max=16))

    @validates_schema
    def check(self, data, **_):
        b0, b1 = _parse_range(data["before"])
        a0, a1 = _parse_range(data["after"])
        if b1 >= a0:
            raise ValidationError("The 'before' period must end before the 'after' period starts.", "after")
        aoi = data["aoi"]
        if aoi.get("type") == "Feature":
            aoi = aoi.get("geometry") or {}
            data["aoi"] = aoi
        if aoi.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValidationError("aoi must be a Polygon or MultiPolygon.", "aoi")
        try:
            geom = shape(aoi)
        except Exception:  # noqa: BLE001
            raise ValidationError("aoi is not valid GeoJSON.", "aoi")
        if geom.is_empty or not geom.is_valid:
            raise ValidationError("aoi geometry is empty or self-intersecting.", "aoi")
        km2 = _area_km2(geom)
        cfg = current_app.config
        if km2 < cfg["MIN_AOI_KM2"] or km2 > cfg["MAX_AOI_KM2"]:
            raise ValidationError(f"The area is {km2:.2f} km²; it must be between {cfg['MIN_AOI_KM2']} and {cfg['MAX_AOI_KM2']} km².", "aoi")
        p = data.get("parcels")
        if p is not None and (p.get("type") != "FeatureCollection" or not isinstance(p.get("features"), list)):
            raise ValidationError("parcels must be a GeoJSON FeatureCollection.", "parcels")
        if p is not None and len(p["features"]) > 5000:
            raise ValidationError("At most 5000 parcels per analysis.", "parcels")


def _area_km2(geom):
    from ..services.geo import area_km2
    from shapely.geometry import MultiPolygon, Polygon

    return area_km2(MultiPolygon([geom]) if isinstance(geom, Polygon) else geom)


class RegionQuerySchema(Schema):
    triage = fields.Str(load_default=None, metadata={"description": "csv of green,yellow,red"})
    review_required = fields.Bool(load_default=None)
    review_status = fields.Str(load_default=None, metadata={"description": "csv of pending,auto_accepted,not_sampled,accepted,rejected,edited"})
    change_type = fields.Str(load_default=None)
    min_confidence = fields.Float(load_default=None)
    max_confidence = fields.Float(load_default=None)


class QueueQuerySchema(Schema):
    status = fields.Str(load_default="pending")
    limit = fields.Int(load_default=200, validate=validate.Range(min=1, max=1000))


class ReviewSchema(Schema):
    decision = fields.Str(required=True, validate=validate.OneOf(["accept", "reject", "edit"]))
    edited_change_type = fields.Str(load_default=None)
    comment = fields.Str(load_default="", validate=validate.Length(max=2000))
    evidence_photo_urls = fields.List(fields.Str(validate=validate.Length(max=500)), load_default=list)
    photo = fields.Str(load_default=None, validate=validate.Length(max=200))

    @validates_schema
    def check(self, data, **_):
        if data["decision"] == "edit" and not data.get("edited_change_type"):
            raise ValidationError("edited_change_type is required when decision is 'edit'.", "edited_change_type")


class LedgerQuerySchema(Schema):
    limit = fields.Int(load_default=100, validate=validate.Range(min=1, max=1000))


# ------------------------------------------------------------------------------------------------ analyses
@blp.route("/analyses", methods=["GET"])
@auth()
@blp.response(200)
def list_analyses():
    """All analyses, newest first (cards for the list screen)."""
    return {"items": store().list()}


@blp.route("/analyses", methods=["POST"])
@auth()
@blp.arguments(AnalysisCreateSchema)
@blp.response(202)
def create_analysis(data):
    """Start an analysis. With the AI service connected it runs live (poll GET /analyses/{id}); without it the delivered
    real result that overlaps the area is opened instead (`mode: "packaged"`, with a note)."""
    status, body = _run(analysis_runner.start_analysis, store(), current_app.config, data)
    return body, status


@blp.route("/analyses/<analysis_id>", methods=["GET"])
@auth()
@blp.response(200)
def get_analysis(analysis_id):
    """Status, then (when completed) the full summary.json plus `warnings` and the list of available files."""
    return _run(store().summary, analysis_id)


@blp.route("/analyses/<analysis_id>/regions", methods=["GET"])
@auth()
@blp.arguments(RegionQuerySchema, location="query")
@blp.response(200)
def analysis_regions(args, analysis_id):
    """GeoJSON of changed regions with their current review state. A null `confidence` stays null."""
    fc = _run(store().regions, analysis_id, triage=_csv(args["triage"]), review_status=_csv(args["review_status"]),
              change_type=_csv(args["change_type"]), min_conf=args["min_confidence"], max_conf=args["max_confidence"])
    if args["review_required"] is not None:
        fc["features"] = [f for f in fc["features"] if bool(f["properties"].get("review_required")) == args["review_required"]]
    return fc


@blp.route("/analyses/<analysis_id>/parcels", methods=["GET"])
@auth()
@blp.response(200)
def analysis_parcels(analysis_id):
    """Per-farm change % and confidence (empty collection when no parcels were uploaded)."""
    return _run(store().parcels, analysis_id)


@blp.route("/analyses/<analysis_id>/parcels/report.pdf", methods=["GET"])
@auth()
def parcels_report(analysis_id):
    """One-page-per-60-farms PDF table (for insurers)."""
    s = store()
    summary = _run(s.summary, analysis_id)
    fc = _run(s.parcels, analysis_id)
    if not fc["features"]:
        abort(404, message="This analysis has no parcels.")
    from ..services.parcel_report import build_pdf

    return send_file(io.BytesIO(build_pdf(summary, fc)), mimetype="application/pdf", download_name=f"parcels-{analysis_id}.pdf")


@blp.route("/analyses/<analysis_id>/files/<name>", methods=["GET"])
@auth()
@blp.doc(responses={200: {"description": "PNG / GeoJSON / JSON / GeoTIFF (COG)"}})
def analysis_file(analysis_id, name):
    path = _run(store().file_path, analysis_id, name)
    return send_file(path, mimetype=_MIME.get(name.rsplit(".", 1)[-1], "application/octet-stream"), max_age=300, conditional=True)


@blp.route("/analyses/<analysis_id>/verify", methods=["GET"])
@auth()
@blp.response(200)
def verify_analysis(analysis_id):
    """Re-hash the delivered files and compare with the sealed ledger record."""
    problems = _run(store().verify_analysis_files, analysis_id)
    return {"analysis_id": analysis_id, "ok": not problems, "problems": problems}


@blp.route("/analyses/<analysis_id>/photos/<name>", methods=["GET"])
@auth()
@blp.doc(responses={200: {"description": "Field photo"}})
def analysis_photo(analysis_id, name):
    return send_file(_run(store().photo_path, analysis_id, name), max_age=300, conditional=True)


# ------------------------------------------------------------------------------------------------ review
@blp.route("/analyses/review-queue", methods=["GET"])
@auth()
@blp.arguments(QueueQuerySchema, location="query")
@blp.response(200)
def review_queue(args):
    """Regions waiting for a person, across all analyses. Red first, then biggest area."""
    s = store()
    want = _csv(args["status"]) or {"pending"}
    items = []
    for card in s.list():
        if card["status"] != "completed":
            continue
        for f in s.regions(card["analysis_id"], review_status=want)["features"]:
            p = f["properties"]
            items.append({**f, "properties": {**p, "analysis_id": card["analysis_id"], "aoi_name": card["aoi_name"],
                                              "synthetic_demo": card["synthetic_demo"]}})
    order = {"red": 0, "yellow": 1, "green": 2}
    items.sort(key=lambda f: (order.get(f["properties"].get("triage"), 3), -(f["properties"].get("area_m2") or 0)))
    return {"type": "FeatureCollection", "features": items[: args["limit"]], "meta": {"count": len(items)}}


@blp.route("/regions/<region_id>/review", methods=["POST"])
@auth()
@blp.arguments(ReviewSchema)
@blp.response(200)
def review_region(data, region_id):
    """accept | reject | edit (+ comment, optional photo). The reviewer is the signed-in user. Appends to the ledger."""
    user = current_user()
    res = _run(store().review, region_id, data["decision"], user.email, comment=data["comment"],
               edited_change_type=data["edited_change_type"], photo=data["photo"], evidence_photo_urls=data["evidence_photo_urls"])
    return {"ok": True, **res}


@blp.route("/regions/<region_id>/photo", methods=["POST"])
@auth()
@blp.response(201)
def upload_photo(region_id):
    """Multipart field `photo` (JPG/PNG/WEBP, <= 8 MB). Returns the file name to send with the review as `photo`."""
    from flask import request

    f = request.files.get("photo")
    if f is None:
        abort(422, message="Send the image in a multipart field named 'photo'.")
    name = _run(store().save_photo, region_id, f.read(), f.filename)
    aid = region_id.rsplit("-r", 1)[0]
    return {"photo": name, "url": f"/api/v1/analyses/{aid}/photos/{name}"}


# ------------------------------------------------------------------------------------------------ ledger / model / meta
@blp.route("/ledger", methods=["GET"])
@auth()
@blp.arguments(LedgerQuerySchema, location="query")
@blp.response(200)
def get_ledger(args):
    """Timeline of analyses and reviews, newest first, with whether the hash chain is intact."""
    out = store().ledger(limit=args["limit"])
    return {"valid": out["chain"]["valid"], "first_invalid_index": out["chain"]["broken_at"], "reason": out["chain"]["reason"],
            "length": out["chain"]["length"], "records": out["items"]}


@blp.route("/models/current", methods=["GET"])
@auth()
@blp.response(200)
def models_current():
    """Numbers for the 'how accurate is the system' screen."""
    return store().model_current()


@blp.route("/meta", methods=["GET"])
@auth()
@blp.response(200)
def meta():
    """Change types, colours and triage meaning. The UI must read colours from here, never hard-code them."""
    return store().meta()
