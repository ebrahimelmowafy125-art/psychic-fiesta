import os
from datetime import date, timedelta

from flask import current_app
from sqlalchemy import select

from ..extensions import db
from ..models import Scan, ScanStatus
from . import imagery
from . import imagery_providers as ip


class ScanRegistrationError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def storage_root():
    return os.path.realpath(current_app.config["IMAGE_STORAGE_DIR"])


def resolve_image(rel_path):
    """Absolute path for a stored image; refuses anything outside IMAGE_STORAGE_DIR."""
    root = storage_root()
    path = os.path.realpath(os.path.join(root, rel_path))
    if not path.startswith(root + os.sep):
        raise ScanRegistrationError("Image path must be inside the image storage directory.")
    return path


def _tile_ref(scene):
    """What we remember about a scene - also what the model service needs to fetch bands B2/B3/B4/B8."""
    return {
        "provider": scene["provider"], "collection": ip.COLLECTION, "id": scene["id"],
        "datetime": scene["datetime"], "cloud_cover": scene["cloud_cover"], "tile": scene.get("tile"),
        "bands": ["B02", "B03", "B04", "B08"], "tile_size": 256,
    }


def _resolve_scene(aoi, target, scene_id, max_cloud, window, prefer_tile=None):
    if scene_id:
        try:
            return ip.get_scene(scene_id)
        except ip.ImageryError as e:
            raise ScanRegistrationError(str(e), 422 if "not found" in str(e) else 502)
    if target is None:
        raise ScanRegistrationError("Provide a date or a scene id for both the before and after image.")
    if ip.provider_name() == "placeholder":
        return ip.placeholder_scene(target)  # exact date, no snapping, so demo/test data is predictable
    try:
        found = ip.search_scenes(aoi, target - timedelta(days=window), target + timedelta(days=window), max_cloud)
    except ip.ImageryError as e:
        raise ScanRegistrationError(str(e), 502)
    scene = ip.pick_scene(found, target, prefer_tile)
    if scene is None:
        raise ScanRegistrationError(
            f"No Sentinel-2 scene with up to {max_cloud:g}% clouds within ±{window} days of {target}. "
            "Raise the cloud limit or choose other dates."
        )
    return scene


def register_scan(area, before_date=None, after_date=None, before_image=None, after_image=None,
                  before_tiles=None, after_tiles=None, bounds=None, before_scene_id=None, after_scene_id=None,
                  max_cloud=None, window_days=None):
    """Register an image pair.

    * manual images given   -> use those files (data pipeline / CLI)
    * IMAGERY_PROVIDER=planetary   -> pick real Sentinel-2 scenes (previews are downloaded when the job runs)
    * IMAGERY_PROVIDER=placeholder -> generate synthetic imagery immediately
    """
    cfg = current_app.config
    max_cloud = cfg["IMAGERY_MAX_CLOUD"] if max_cloud is None else max_cloud
    window = cfg["IMAGERY_WINDOW_DAYS"] if window_days is None else window_days
    if bool(before_image) != bool(after_image):
        raise ScanRegistrationError("Provide both before_image and after_image, or neither.")

    source = "manual"
    if before_image:
        if not (before_date and after_date):
            raise ScanRegistrationError("before_date and after_date are required with manual images.")
        for rel in (before_image, after_image):
            if not os.path.isfile(resolve_image(rel)):
                raise ScanRegistrationError(f"Image not found in storage: {rel}")
        bounds = bounds or area.bounds
    else:
        aoi = area.shape
        after = _resolve_scene(aoi, after_date, after_scene_id, max_cloud, window)
        before = _resolve_scene(aoi, before_date, before_scene_id, max_cloud, window, prefer_tile=after.get("tile"))
        before_date, after_date = date.fromisoformat(before["date"]), date.fromisoformat(after["date"])
        before_tiles, after_tiles = before_tiles or _tile_ref(before), after_tiles or _tile_ref(after)
        source = after["provider"]

    if before_date >= after_date:
        raise ScanRegistrationError(f"The before image ({before_date}) must be older than the after image ({after_date}).")
    exists = db.session.scalar(
        select(Scan.id).where(Scan.area_id == area.id, Scan.before_date == before_date, Scan.after_date == after_date)
    )
    if exists:
        raise ScanRegistrationError("A scan for this region and date pair already exists.", status=409)

    if source == "placeholder":
        before_image, after_image, bounds = imagery.generate_pair(area, before_date, after_date, storage_root())
    elif source != "manual":  # real imagery: files are downloaded by the job
        base = f"areas/{area.id}/{before_date}_{after_date}"
        before_image, after_image, bounds = f"{base}_before.png", f"{base}_after.png", area.bounds

    scan = Scan(
        area_id=area.id, before_date=before_date, after_date=after_date,
        before_image_path=before_image, after_image_path=after_image,
        before_tiles=before_tiles, after_tiles=after_tiles, bounds=list(bounds),
        status=ScanStatus.PENDING, source=source,
    )
    db.session.add(scan)
    db.session.commit()
    return scan
