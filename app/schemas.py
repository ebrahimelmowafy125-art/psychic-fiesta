from marshmallow import Schema, ValidationError, fields, validate, validates_schema, EXCLUDE
from shapely.geometry import mapping

from .geo_types import decode

from .models import AreaKind, ChangeStatus, Decision, Role, ScanStatus


class GeometryField(fields.Field):
    """Serialises a PostGIS geometry column to a GeoJSON geometry object."""

    def _serialize(self, value, attr, obj, **kwargs):
        return None if value is None else mapping(decode(value))


# ---------- generic ----------
class PageArgsSchema(Schema):
    page = fields.Int(load_default=1, validate=validate.Range(min=1))
    per_page = fields.Int(load_default=20, validate=validate.Range(min=1, max=100))


class PageMetaSchema(Schema):
    page = fields.Int()
    per_page = fields.Int()
    total = fields.Int()
    pages = fields.Int()


def paged(item_schema, meta_schema=PageMetaSchema):
    name = f"Paged{item_schema.__name__.replace('Schema', '')}"
    return type(
        name + "Schema",
        (Schema,),
        {"items": fields.List(fields.Nested(item_schema)), "meta": fields.Nested(meta_schema)},
    )


# ---------- auth & users ----------
class LoginSchema(Schema):
    email = fields.Email(required=True)
    password = fields.Str(required=True, load_only=True)


class UserSchema(Schema):
    id = fields.Int(dump_only=True)
    email = fields.Email(dump_only=True)
    name = fields.Str(dump_only=True)
    role = fields.Str(dump_only=True)
    is_active = fields.Bool(dump_only=True)
    created_at = fields.DateTime(dump_only=True)


class TokenSchema(Schema):
    access_token = fields.Str()
    refresh_token = fields.Str()
    user = fields.Nested(UserSchema)


class AccessTokenSchema(Schema):
    access_token = fields.Str()


class UserCreateSchema(Schema):
    email = fields.Email(required=True)
    name = fields.Str(load_default="", validate=validate.Length(max=120))
    password = fields.Str(required=True, validate=validate.Length(min=8, max=128))
    role = fields.Str(load_default=Role.USER, validate=validate.OneOf(Role.ALL))


class RegisterSchema(Schema):
    """Public sign-up. A `role` sent by the client is ignored: new accounts are always plain users."""

    class Meta:
        unknown = EXCLUDE

    name = fields.Str(required=True, validate=validate.Length(min=1, max=120))
    email = fields.Email(required=True)
    password = fields.Str(required=True, validate=validate.Length(min=8, max=128))


class UserUpdateSchema(Schema):
    name = fields.Str(validate=validate.Length(max=120))
    password = fields.Str(validate=validate.Length(min=8, max=128))
    role = fields.Str(validate=validate.OneOf(Role.ALL))
    is_active = fields.Bool()


# ---------- areas ----------
class AreaSchema(Schema):
    id = fields.Int(dump_only=True)
    name = fields.Str()
    description = fields.Str(allow_none=True)
    kind = fields.Str(validate=validate.OneOf(AreaKind.ALL), metadata={"description": "`domain` = the monitored zone (Nile Delta); `aoi` = a region drawn by a user."})
    area_km2 = fields.Float(allow_none=True)
    geometry = GeometryField()
    bounds = fields.List(fields.Float())
    created_by_id = fields.Int(allow_none=True)
    created_at = fields.DateTime()


class AreaQuerySchema(PageArgsSchema):
    kind = fields.Str(validate=validate.OneOf(AreaKind.ALL))


class AreaWriteSchema(Schema):
    name = fields.Str(required=True, validate=validate.Length(min=1, max=120))
    description = fields.Str(load_default=None, allow_none=True)
    kind = fields.Str(load_default=AreaKind.AOI, validate=validate.OneOf(AreaKind.ALL), metadata={"description": "Only admins may create a `domain`."})
    geojson = fields.Raw(required=True, metadata={"description": "GeoJSON Polygon/MultiPolygon, Feature or FeatureCollection (EPSG:4326)."})


class AreaUpdateSchema(Schema):
    name = fields.Str(validate=validate.Length(min=1, max=120))
    description = fields.Str(allow_none=True)
    geojson = fields.Raw()


# ---------- scans ----------
class ScanSchema(Schema):
    id = fields.Int()
    area_id = fields.Int()
    area_name = fields.Str()
    before_date = fields.Date()
    after_date = fields.Date()
    status = fields.Str(validate=validate.OneOf(ScanStatus.ALL))
    stage = fields.Str(allow_none=True, metadata={"description": "queued | downloading_imagery | detecting | done | failed"})
    source = fields.Str(metadata={"description": "planetary (real Sentinel-2) | placeholder | manual"})
    error = fields.Str(allow_none=True)
    model_version = fields.Str(allow_none=True)
    is_simulated = fields.Bool(metadata={"description": "true when detections come from the mock model."})
    bounds = fields.List(fields.Float())
    before_tiles = fields.Raw(allow_none=True, metadata={"description": "Scene reference: provider, id, datetime, cloud_cover, tile, bands."})
    after_tiles = fields.Raw(allow_none=True)
    changes_count = fields.Int()
    created_at = fields.DateTime()
    started_at = fields.DateTime(allow_none=True)
    finished_at = fields.DateTime(allow_none=True)


class ScanQuerySchema(PageArgsSchema):
    area_id = fields.Int()
    status = fields.Str(validate=validate.OneOf(ScanStatus.ALL))


class ScanCreateSchema(Schema):
    area_id = fields.Int(required=True)
    before_date = fields.Date(metadata={"description": "Wanted date; snapped to the nearest low-cloud Sentinel-2 scene."})
    after_date = fields.Date()
    before_scene_id = fields.Str(metadata={"description": "Exact scene id from GET /imagery/scenes (overrides the date)."})
    after_scene_id = fields.Str()
    max_cloud = fields.Float(validate=validate.Range(min=0, max=100))
    window_days = fields.Int(validate=validate.Range(min=0, max=30))
    run = fields.Bool(load_default=False, metadata={"description": "Start the analysis immediately."})
    before_image = fields.Str(metadata={"description": "Manual mode: RGB preview PNG path relative to IMAGE_STORAGE_DIR."})
    after_image = fields.Str()
    before_tiles = fields.Raw(metadata={"description": "Tile references (256x256; bands B2,B3,B4,B8). Opaque JSON passed to the model."})
    after_tiles = fields.Raw()
    bounds = fields.List(fields.Float(), validate=validate.Length(equal=4), metadata={"description": "[minx,miny,maxx,maxy] covered by the previews. Defaults to the area bounds."})

    @validates_schema
    def _need_before_and_after(self, data, **_):
        if not (data.get("before_date") or data.get("before_scene_id")):
            raise ValidationError("Provide before_date or before_scene_id.", "before_date")
        if not (data.get("after_date") or data.get("after_scene_id")):
            raise ValidationError("Provide after_date or after_scene_id.", "after_date")


class ScanStatusSchema(Schema):
    id = fields.Int()
    status = fields.Str()
    stage = fields.Str(allow_none=True)
    error = fields.Str(allow_none=True)
    is_simulated = fields.Bool()
    changes_count = fields.Int()
    started_at = fields.DateTime(allow_none=True)
    finished_at = fields.DateTime(allow_none=True)


class ScanRunSchema(Schema):
    scan_id = fields.Int()
    status = fields.Str()
    task_id = fields.Str()


# ---------- imagery ----------
class ProviderSchema(Schema):
    provider = fields.Str(metadata={"description": "planetary (real Sentinel-2 L2A) or placeholder (synthetic)."})
    collection = fields.Str()
    max_cloud = fields.Float()
    window_days = fields.Int()
    min_aoi_km2 = fields.Float()
    max_aoi_km2 = fields.Float()
    simulated_detections = fields.Bool(metadata={"description": "true while MODEL_BACKEND=mock."})


class SceneQuerySchema(Schema):
    area_id = fields.Int(required=True)
    start = fields.Date()
    end = fields.Date()
    max_cloud = fields.Float(validate=validate.Range(min=0, max=100))


class SceneSchema(Schema):
    id = fields.Str()
    datetime = fields.Str()
    date = fields.Str()
    cloud_cover = fields.Float()
    tile = fields.Str(allow_none=True)
    platform = fields.Str(allow_none=True)
    provider = fields.Str()


class SceneListSchema(Schema):
    provider = fields.Str()
    start = fields.Date()
    end = fields.Date()
    max_cloud = fields.Float()
    scenes = fields.List(fields.Nested(SceneSchema))


# ---------- changes ----------
class ReviewSchema(Schema):
    id = fields.Int()
    change_id = fields.Int()
    reviewer_id = fields.Int()
    reviewer_name = fields.Str()
    decision = fields.Str()
    note = fields.Str(allow_none=True)
    created_at = fields.DateTime()


class ChangeSchema(Schema):
    id = fields.Int()
    scan_id = fields.Int()
    area_id = fields.Int()
    before_date = fields.Date()
    after_date = fields.Date()
    geometry = GeometryField()
    area_m2 = fields.Float()
    confidence = fields.Float()
    status = fields.Str(validate=validate.OneOf(ChangeStatus.ALL))
    created_at = fields.DateTime()


class ChangeDetailSchema(ChangeSchema):
    reviews = fields.List(fields.Nested(ReviewSchema))


class ChangeFeatureSchema(Schema):
    type = fields.Str(dump_default="Feature")
    id = fields.Int()
    geometry = fields.Raw()
    properties = fields.Raw()


class FeatureCollectionSchema(Schema):
    type = fields.Str(dump_default="FeatureCollection")
    features = fields.List(fields.Nested(ChangeFeatureSchema))
    meta = fields.Raw()


class ChangeFilterMixin:
    status = fields.Str(metadata={"description": "Comma-separated: auto_accepted,needs_review,confirmed,rejected"})
    min_confidence = fields.Float(validate=validate.Range(min=0, max=1))
    max_confidence = fields.Float(validate=validate.Range(min=0, max=1))
    bbox = fields.Str(metadata={"description": "minx,miny,maxx,maxy (EPSG:4326)"})


class ScanChangesQuerySchema(Schema, ChangeFilterMixin):
    include_rejected = fields.Bool(load_default=False, metadata={"description": "Rejected changes are hidden unless requested (or filtered via status)."})
    limit = fields.Int(load_default=2000, validate=validate.Range(min=1, max=10000))


class ChangeListQuerySchema(PageArgsSchema, ChangeFilterMixin):
    scan_id = fields.Int()
    area_id = fields.Int()
    sort = fields.Str(load_default="created_at", validate=validate.OneOf(["created_at", "confidence", "area_m2", "status", "after_date", "id"]))
    order = fields.Str(load_default="desc", validate=validate.OneOf(["asc", "desc"]))


class ReviewCreateSchema(Schema):
    decision = fields.Str(required=True, validate=validate.OneOf(Decision.ALL))
    note = fields.Str(load_default=None, allow_none=True, validate=validate.Length(max=2000))


# ---------- notifications ----------
class NotificationSchema(Schema):
    id = fields.Int()
    type = fields.Str()
    message = fields.Str()
    change_id = fields.Int(allow_none=True)
    scan_id = fields.Int(allow_none=True)
    is_read = fields.Bool()
    created_at = fields.DateTime()


class NotificationMetaSchema(PageMetaSchema):
    unread_count = fields.Int()


class NotificationQuerySchema(PageArgsSchema):
    unread_only = fields.Bool(load_default=False)


# ---------- settings & stats ----------
class SettingsSchema(Schema):
    review_threshold = fields.Float(validate=validate.Range(min=0, max=1))
    min_confidence = fields.Float(validate=validate.Range(min=0, max=1))


class StatsQuerySchema(Schema):
    area_id = fields.Int()


class StatsSchema(Schema):
    totals = fields.Dict(keys=fields.Str(), values=fields.Int())
    total_changes = fields.Int()
    pending_review = fields.Int()
    last_scan_date = fields.Date(allow_none=True)
    latest_scan_id = fields.Int(allow_none=True)
    new_changes_latest_scan = fields.Int()
    per_scan = fields.List(fields.Dict())
    per_week = fields.List(fields.Dict())


# ---------- paged variants (created once so OpenAPI component names are unique) ----------
PagedAreaSchema = paged(AreaSchema)
PagedUserSchema = paged(UserSchema)
PagedScanSchema = paged(ScanSchema)
PagedChangeSchema = paged(ChangeSchema)
PagedNotificationSchema = paged(NotificationSchema, NotificationMetaSchema)
