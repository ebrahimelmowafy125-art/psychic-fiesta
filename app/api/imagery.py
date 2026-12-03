from datetime import date, timedelta

from flask import current_app
from flask_smorest import Blueprint, abort

from ..extensions import db
from ..models import Area, AreaKind
from ..schemas import ProviderSchema, SceneListSchema, SceneQuerySchema
from ..security import auth
from ..services import imagery_providers as ip

blp = Blueprint("imagery", __name__, url_prefix="/api/v1/imagery", description="Satellite scene catalogue (Sentinel-2)")


@blp.route("/provider", methods=["GET"])
@auth()
@blp.response(200, ProviderSchema)
def provider():
    cfg = current_app.config
    return {
        "provider": ip.provider_name(), "collection": ip.COLLECTION, "max_cloud": cfg["IMAGERY_MAX_CLOUD"],
        "window_days": cfg["IMAGERY_WINDOW_DAYS"], "min_aoi_km2": cfg["MIN_AOI_KM2"], "max_aoi_km2": cfg["MAX_AOI_KM2"],
        "simulated_detections": cfg["MODEL_BACKEND"].lower() == "mock",
    }


@blp.route("/scenes", methods=["GET"])
@auth()
@blp.arguments(SceneQuerySchema, location="query")
@blp.response(200, SceneListSchema)
def scenes(args):
    """Available low-cloud scenes that fully cover a region, newest first. Pick one as 'before' and one as 'after'."""
    area = db.get_or_404(Area, args["area_id"])
    if area.kind == AreaKind.DOMAIN:
        abort(422, message="Select a smaller region inside the monitored zone first.")
    end = args.get("end") or date.today()
    start = args.get("start") or end - timedelta(days=60)
    max_cloud = args.get("max_cloud", current_app.config["IMAGERY_MAX_CLOUD"])
    if start > end:
        abort(422, message="start must not be after end.")
    if (end - start).days > 400:
        abort(422, message="The date range may not exceed 400 days.")
    try:
        found = ip.search_scenes(area.shape, start, end, max_cloud)
    except ip.ImageryError as e:
        abort(502, message=str(e))
    return {"provider": ip.provider_name(), "start": start, "end": end, "max_cloud": max_cloud, "scenes": found}
