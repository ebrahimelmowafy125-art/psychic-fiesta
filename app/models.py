from datetime import datetime, timezone

from sqlalchemy import event, func, select
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db
from .geo_types import UTCDateTime, decode, geometry_column


def utcnow():
    return datetime.now(timezone.utc)


class Role:
    ADMIN = "admin"
    USER = "user"      # a normal account: draws regions, runs analyses, checks results
    ALL = (ADMIN, USER)


class AreaKind:
    DOMAIN = "domain"  # the monitored zone (Nile Delta); too big to analyse directly
    AOI = "aoi"        # a region of interest drawn by a user, analysed scan by scan
    ALL = (DOMAIN, AOI)


class ScanStatus:
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"
    ALL = (PENDING, PROCESSING, DONE, FAILED)


class ScanStage:
    QUEUED = "queued"
    DOWNLOADING = "downloading_imagery"
    DETECTING = "detecting"
    DONE = "done"
    FAILED = "failed"


class ChangeStatus:
    AUTO_ACCEPTED = "auto_accepted"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    ALL = (AUTO_ACCEPTED, NEEDS_REVIEW, CONFIRMED, REJECTED)


class Decision:
    CONFIRM = "confirm"
    REJECT = "reject"
    ALL = (CONFIRM, REJECT)


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False, default="")
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=Role.USER)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Area(db.Model):
    __tablename__ = "areas"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    description = db.Column(db.Text, nullable=True)
    kind = db.Column(db.String(20), nullable=False, default=AreaKind.AOI, index=True)
    area_km2 = db.Column(db.Float, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    geometry = db.Column(geometry_column("MULTIPOLYGON"), nullable=False)
    created_at = db.Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
    scans = db.relationship("Scan", back_populates="area", cascade="all, delete-orphan")

    @property
    def shape(self):
        return decode(self.geometry)

    @property
    def bounds(self):
        return list(self.shape.bounds)


class Scan(db.Model):
    """An image pair (before/after) for an Area."""

    __tablename__ = "scans"
    __table_args__ = (db.UniqueConstraint("area_id", "before_date", "after_date", name="uq_scan_pair"),)
    id = db.Column(db.Integer, primary_key=True)
    area_id = db.Column(db.Integer, db.ForeignKey("areas.id", ondelete="CASCADE"), nullable=False, index=True)
    before_date = db.Column(db.Date, nullable=False)
    after_date = db.Column(db.Date, nullable=False, index=True)
    before_image_path = db.Column(db.String(500), nullable=False)  # relative to IMAGE_STORAGE_DIR
    after_image_path = db.Column(db.String(500), nullable=False)
    before_tiles = db.Column(db.JSON, nullable=True)  # scene/tile reference (provider, id, cloud, bands B2/B3/B4/B8)
    after_tiles = db.Column(db.JSON, nullable=True)
    bounds = db.Column(db.JSON, nullable=False)  # [minx, miny, maxx, maxy] covered by the previews
    status = db.Column(db.String(20), nullable=False, default=ScanStatus.PENDING, index=True)
    stage = db.Column(db.String(30), nullable=True)   # queued | downloading_imagery | detecting | done | failed
    source = db.Column(db.String(30), nullable=False, default="manual")  # planetary | placeholder | manual
    error = db.Column(db.Text, nullable=True)
    model_version = db.Column(db.String(120), nullable=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=utcnow)
    started_at = db.Column(UTCDateTime(), nullable=True)
    finished_at = db.Column(UTCDateTime(), nullable=True)
    area = db.relationship("Area", back_populates="scans")
    changes = db.relationship("Change", back_populates="scan", cascade="all, delete-orphan", passive_deletes=True)

    @property
    def area_name(self):
        return self.area.name

    @property
    def is_simulated(self):
        return (self.model_version or "").startswith("mock")

    @property
    def changes_count(self):
        return db.session.scalar(select(func.count(Change.id)).where(Change.scan_id == self.id)) or 0


class Change(db.Model):
    __tablename__ = "changes"
    __table_args__ = (db.CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_change_confidence"),)
    id = db.Column(db.Integer, primary_key=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True)
    geometry = db.Column(geometry_column("POLYGON"), nullable=False)
    area_m2 = db.Column(db.Float, nullable=False)
    minx = db.Column(db.Float, nullable=False)  # bbox columns: fast, DB-agnostic spatial filtering
    miny = db.Column(db.Float, nullable=False)
    maxx = db.Column(db.Float, nullable=False)
    maxy = db.Column(db.Float, nullable=False)
    confidence = db.Column(db.Float, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, index=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=utcnow)
    scan = db.relationship("Scan", back_populates="changes")
    reviews = db.relationship(
        "Review", back_populates="change", cascade="all, delete-orphan", order_by="Review.created_at.desc()"
    )

    @property
    def area_id(self):
        return self.scan.area_id

    @property
    def before_date(self):
        return self.scan.before_date

    @property
    def after_date(self):
        return self.scan.after_date


class Review(db.Model):
    __tablename__ = "reviews"
    id = db.Column(db.Integer, primary_key=True)
    change_id = db.Column(db.Integer, db.ForeignKey("changes.id", ondelete="CASCADE"), nullable=False, index=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    decision = db.Column(db.String(20), nullable=False)
    note = db.Column(db.Text, nullable=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=utcnow)
    change = db.relationship("Change", back_populates="reviews")
    reviewer = db.relationship("User")

    @property
    def reviewer_name(self):
        return self.reviewer.name or self.reviewer.email


class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    type = db.Column(db.String(40), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    change_id = db.Column(db.Integer, db.ForeignKey("changes.id", ondelete="CASCADE"), nullable=True)
    scan_id = db.Column(db.Integer, db.ForeignKey("scans.id", ondelete="CASCADE"), nullable=True)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(UTCDateTime(), nullable=False, default=utcnow, index=True)


class Setting(db.Model):
    __tablename__ = "settings"
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.JSON, nullable=False)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)


@event.listens_for(Change, "before_insert")
def _fill_bbox(_mapper, _conn, target):
    target.minx, target.miny, target.maxx, target.maxy = decode(target.geometry).bounds
