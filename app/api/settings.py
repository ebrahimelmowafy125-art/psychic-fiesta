from flask_smorest import Blueprint, abort

from ..models import Role
from ..schemas import SettingsSchema
from ..security import auth
from ..services.settings_service import get_settings, update_settings

blp = Blueprint("settings", __name__, url_prefix="/api/v1/settings", description="Confidence thresholds")


@blp.route("", methods=["GET"])
@auth()
@blp.response(200, SettingsSchema)
def read_settings():
    return get_settings()


@blp.route("", methods=["PUT"])
@auth(Role.ADMIN)
@blp.arguments(SettingsSchema)
@blp.response(200, SettingsSchema)
def write_settings(data):
    """review_threshold: below it a change needs review. min_confidence: below it a detection is discarded.
    Applies to scans processed from now on."""
    merged = {**get_settings(), **data}
    if merged["min_confidence"] >= merged["review_threshold"]:
        abort(422, message="min_confidence must be lower than review_threshold.")
    return update_settings(data)
