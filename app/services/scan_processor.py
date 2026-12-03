"""Runs the model for a scan and turns its output into Changes / notifications."""
import logging
import os

from shapely.geometry import mapping, shape

from ..extensions import db
from ..geo_types import encode
from ..models import Change, ChangeStatus, Scan, ScanStage, ScanStatus, utcnow
from .change_logic import classify
from .imagery_providers import download_preview
from .model_service import AreaRef, ImageRef, get_model_service
from .notifications import describe_change, notify_all
from .scans import resolve_image
from .settings_service import get_settings

log = logging.getLogger(__name__)


def build_refs(scan):
    def ref(date, rel, tiles):
        return ImageRef(date=date, path=resolve_image(rel), rel_path=rel, tiles=tiles, bounds=scan.bounds)

    return (
        ref(scan.before_date, scan.before_image_path, scan.before_tiles),
        ref(scan.after_date, scan.after_image_path, scan.after_tiles),
    )


def ensure_imagery(scan):
    """Real scenes: download the true-colour previews (once) before the model needs them."""
    for kind in ("before", "after"):
        tiles = getattr(scan, f"{kind}_tiles") or {}
        if tiles.get("provider") != "planetary":
            continue
        path = resolve_image(getattr(scan, f"{kind}_image_path"))
        if not os.path.isfile(path):
            download_preview(tiles["id"], scan.bounds, path)


def _stage(scan, stage):
    scan.stage = stage
    db.session.commit()


def process_scan(scan_id):
    """Returns the number of changes stored, or None on failure (scan.status == 'failed')."""
    scan = db.session.get(Scan, scan_id)
    if scan is None:
        return None
    scan.status, scan.started_at, scan.finished_at, scan.error = ScanStatus.PROCESSING, utcnow(), None, None
    _stage(scan, ScanStage.DOWNLOADING)
    try:
        ensure_imagery(scan)
        _stage(scan, ScanStage.DETECTING)
        area = scan.area
        before, after = build_refs(scan)
        area_ref = AreaRef(id=area.id, name=area.name, geometry=mapping(area.shape), bounds=area.bounds)
        result = get_model_service().predict(before, after, area_ref)
        th = get_settings()

        # Re-running a scan replaces its previous results (reviews/notifications cascade in DB).
        db.session.query(Change).filter(Change.scan_id == scan.id).delete(synchronize_session=False)
        created = []
        for dc in result.changes:
            status = classify(dc.confidence, th["review_threshold"], th["min_confidence"])
            if status is None:
                continue
            ch = Change(
                scan_id=scan.id, geometry=encode(shape(dc.geometry)),
                area_m2=float(dc.area_m2), confidence=float(dc.confidence), status=status,
            )
            db.session.add(ch)
            created.append(ch)
        db.session.flush()
        for ch in created:
            if ch.status == ChangeStatus.AUTO_ACCEPTED:
                notify_all("change_auto_accepted", describe_change(ch), change_id=ch.id, scan_id=scan.id)
        scan.model_version = result.model_version
        scan.status, scan.stage, scan.finished_at = ScanStatus.DONE, ScanStage.DONE, utcnow()
        db.session.commit()
        return len(created)
    except Exception as exc:  # noqa: BLE001 - any failure must end in a 'failed' scan, not a stuck one
        log.exception("Scan %s failed", scan_id)
        db.session.rollback()
        scan = db.session.get(Scan, scan_id)
        scan.status, scan.stage, scan.error, scan.finished_at = ScanStatus.FAILED, ScanStage.FAILED, str(exc)[:1000], utcnow()
        db.session.commit()
        return None
