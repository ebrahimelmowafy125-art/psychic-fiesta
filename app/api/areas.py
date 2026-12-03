import math
import shutil
import os

from flask import current_app
from flask_smorest import Blueprint, abort
from shapely.ops import unary_union
from sqlalchemy import case, select

from ..extensions import db
from ..geo_types import encode
from ..models import Area, AreaKind, Role
from ..schemas import (AreaQuerySchema, AreaSchema, AreaUpdateSchema, AreaWriteSchema, PagedAreaSchema)
from ..security import auth, current_user
from ..services.geo import area_km2, overlap_ratio, parse_area_geojson
from ..services.scans import storage_root
from ..utils import paginate

blp = Blueprint("areas", __name__, url_prefix="/api/v1/areas", description="Monitored zone and user-drawn regions")


def _name_taken(name, exclude_id=None):
    q = db.session.query(Area.id).filter(Area.name == name)
    if exclude_id:
        q = q.filter(Area.id != exclude_id)
    return q.first() is not None


def _validate_region(geom):
    """Size limits + must lie inside the monitored zone (when one exists). Returns km²."""
    cfg = current_app.config
    km2 = area_km2(geom)
    if km2 < cfg["MIN_AOI_KM2"]:
        abort(422, message=f"Region too small ({km2:.2f} km²). Minimum is {cfg['MIN_AOI_KM2']:g} km².")
    if km2 > cfg["MAX_AOI_KM2"]:
        side = math.sqrt(cfg["MAX_AOI_KM2"])
        abort(422, message=f"Region too large ({km2:,.0f} km²). Maximum is {cfg['MAX_AOI_KM2']:g} km² (about {side:.0f} × {side:.0f} km).")
    zones = db.session.scalars(select(Area).where(Area.kind == AreaKind.DOMAIN)).all()
    if zones:
        zone = unary_union([z.shape for z in zones])
        if overlap_ratio(geom, zone) < cfg["DOMAIN_MIN_OVERLAP"]:
            abort(422, message=f"The region must be inside the monitored zone ({', '.join(z.name for z in zones)}).")
    return km2


@blp.route("", methods=["GET"])
@auth()
@blp.arguments(AreaQuerySchema, location="query")
@blp.response(200, PagedAreaSchema)
def list_areas(args):
    stmt = select(Area).order_by(case((Area.kind == AreaKind.DOMAIN, 0), else_=1), Area.name)
    if "kind" in args:
        stmt = stmt.where(Area.kind == args["kind"])
    return paginate(stmt, args["page"], args["per_page"])


@blp.route("/<int:area_id>", methods=["GET"])
@auth()
@blp.response(200, AreaSchema)
def get_area(area_id):
    return db.get_or_404(Area, area_id)


@blp.route("", methods=["POST"])
@auth()
@blp.arguments(AreaWriteSchema)
@blp.response(201, AreaSchema)
def create_area(data):
    """Draw a region to analyse (any signed-in user). Only admins may create the monitored zone (`kind=domain`)."""
    me = current_user()
    if data["kind"] == AreaKind.DOMAIN and me.role != Role.ADMIN:
        abort(403, message="Only admins can create the monitored zone.")
    if _name_taken(data["name"]):
        abort(409, message="A region with this name already exists.")
    geom = parse_area_geojson(data["geojson"])
    km2 = area_km2(geom) if data["kind"] == AreaKind.DOMAIN else _validate_region(geom)
    area = Area(name=data["name"], description=data["description"], kind=data["kind"], area_km2=km2,
                created_by_id=me.id, geometry=encode(geom))
    db.session.add(area)
    db.session.commit()
    return area


def _owned_or_admin(area):
    me = current_user()
    if me.role != Role.ADMIN and (area.kind == AreaKind.DOMAIN or area.created_by_id != me.id):
        abort(403, message="You can only change regions you created.")


@blp.route("/<int:area_id>", methods=["PUT"])
@auth()
@blp.arguments(AreaUpdateSchema)
@blp.response(200, AreaSchema)
def update_area(data, area_id):
    """Rename a region or replace its boundary by uploading new GeoJSON."""
    area = db.get_or_404(Area, area_id)
    _owned_or_admin(area)
    if "name" in data:
        if _name_taken(data["name"], area.id):
            abort(409, message="A region with this name already exists.")
        area.name = data["name"]
    if "description" in data:
        area.description = data["description"]
    if "geojson" in data:
        geom = parse_area_geojson(data["geojson"])
        area.area_km2 = area_km2(geom) if area.kind == AreaKind.DOMAIN else _validate_region(geom)
        area.geometry = encode(geom)
    db.session.commit()
    return area


@blp.route("/<int:area_id>", methods=["DELETE"])
@auth()
@blp.response(204)
def delete_area(area_id):
    """Delete a region with all its scans, changes and stored images."""
    area = db.get_or_404(Area, area_id)
    _owned_or_admin(area)
    db.session.delete(area)
    db.session.commit()
    shutil.rmtree(os.path.join(storage_root(), "areas", str(area_id)), ignore_errors=True)
