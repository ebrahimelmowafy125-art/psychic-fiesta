"""Small geometry helpers (no pyproj dependency; local equirectangular approximation)."""
import math

from flask_smorest import abort
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import transform
from shapely.validation import make_valid

M_PER_DEG = 111_320.0


def polygon_area_m2(geom) -> float:
    lat0 = geom.centroid.y
    kx = M_PER_DEG * math.cos(math.radians(lat0))
    ky = M_PER_DEG
    return float(transform(lambda x, y, z=None: (x * kx, y * ky), geom).area)


def extent_meters(bounds):
    minx, miny, maxx, maxy = bounds
    lat0 = (miny + maxy) / 2
    return (maxx - minx) * M_PER_DEG * math.cos(math.radians(lat0)), (maxy - miny) * M_PER_DEG


def explode_polygons(geom):
    """Yield every Polygon contained in a (Multi)Polygon / GeometryCollection."""
    if geom.is_empty:
        return
    if isinstance(geom, Polygon):
        yield geom
    elif hasattr(geom, "geoms"):
        for g in geom.geoms:
            yield from explode_polygons(g)


def parse_area_geojson(obj) -> MultiPolygon:
    """Accept Polygon / MultiPolygon geometry, Feature or FeatureCollection. Returns a valid MultiPolygon."""
    if not isinstance(obj, dict):
        abort(422, message="geojson must be a JSON object.")
    try:
        t = obj.get("type")
        if t == "FeatureCollection":
            geoms = [shape(f["geometry"]) for f in obj.get("features", []) if f.get("geometry")]
        elif t == "Feature":
            geoms = [shape(obj["geometry"])]
        else:
            geoms = [shape(obj)]
    except Exception:
        abort(422, message="Could not parse GeoJSON geometry.")
    polys = []
    for g in geoms:
        if not g.is_valid:
            g = make_valid(g)
        polys.extend(explode_polygons(g))
    if not polys:
        abort(422, message="GeoJSON must contain at least one Polygon or MultiPolygon.")
    multi = MultiPolygon(polys)
    minx, miny, maxx, maxy = multi.bounds
    if not (-180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90):
        abort(422, message="Coordinates must be lon/lat in EPSG:4326 (lon -180..180, lat -90..90).")
    if multi.area <= 0:
        abort(422, message="Polygon has zero area.")
    return multi


def default_area_geometry() -> MultiPolygon:
    """PLACEHOLDER rectangle around New Damietta, Egypt. Replace by uploading the real GeoJSON."""
    from shapely.geometry import box

    return MultiPolygon([box(31.64, 31.38, 31.76, 31.46)])


def area_km2(geom) -> float:
    """Area of a (Multi)Polygon in km² (local equirectangular approximation)."""
    return sum(polygon_area_m2(p) for p in explode_polygons(geom)) / 1_000_000.0


def overlap_ratio(geom, zone) -> float:
    """Share (0..1) of `geom` that lies inside `zone`."""
    if geom.is_empty or geom.area == 0:
        return 0.0
    return float(geom.buffer(0).intersection(zone.buffer(0)).area / geom.area)


def default_domain_geometry() -> MultiPolygon:
    """PLACEHOLDER outline of the Nile Delta (lon, lat) - coarse. Replace by uploading a precise GeoJSON."""
    ring = [
        (29.95, 31.15), (30.10, 31.40), (30.60, 31.55), (31.20, 31.60), (31.85, 31.55), (32.30, 31.30),
        (32.40, 30.95), (32.30, 30.55), (31.80, 30.20), (31.40, 29.95), (31.10, 29.95), (30.70, 30.30),
        (30.25, 30.65), (29.95, 31.15),
    ]
    return MultiPolygon([Polygon(ring)])
