"""Deterministic fake change layout shared by the mock model and the placeholder imagery,
so the polygons the "model" returns line up with what is painted in the after-image."""
import math
import random
import zlib

from shapely.affinity import rotate
from shapely.geometry import Point, Polygon, box, mapping

from ..geo import M_PER_DEG, explode_polygons, extent_meters, polygon_area_m2


def layout_seed(area_id, before_date, after_date) -> int:
    return zlib.crc32(f"{area_id}:{before_date}:{after_date}".encode())


def _confidence(rng):
    r = rng.random()
    if r < 0.08:
        return round(rng.uniform(0.01, 0.049), 3)   # below MIN_CONFIDENCE -> discarded
    if r < 0.45:
        return round(rng.uniform(0.08, 0.49), 3)    # low confidence -> human review
    return round(rng.uniform(0.5, 0.97), 3)         # high confidence -> auto accepted


def generate_layout(area_geom, seed, n=None):
    rng = random.Random(seed)
    minx, miny, maxx, maxy = area_geom.bounds
    kx = M_PER_DEG * math.cos(math.radians((miny + maxy) / 2))
    ky = M_PER_DEG
    wm, hm = extent_meters(area_geom.bounds)
    scale = max(1.0, min(max(wm, hm) / 4000.0, 6.0))  # bigger regions -> bigger fake patches
    n = n or rng.randint(6, 10)
    out, attempts = [], 0
    while len(out) < n and attempts < 300:
        attempts += 1
        px, py = rng.uniform(minx, maxx), rng.uniform(miny, maxy)
        if not area_geom.contains(Point(px, py)):
            continue
        if rng.random() < 0.55:  # rotated rectangle (buildings, plots)
            w, h = rng.uniform(40, 240) * scale, rng.uniform(30, 160) * scale
            poly = box(px - w / 2 / kx, py - h / 2 / ky, px + w / 2 / kx, py + h / 2 / ky)
            poly = rotate(poly, rng.uniform(0, 90), origin=(px, py))
        else:  # irregular blob (clearing)
            k, radius = rng.randint(6, 10), rng.uniform(40, 160) * scale
            pts = []
            for i in range(k):
                ang = 2 * math.pi * i / k + rng.uniform(-0.2, 0.2)
                r = radius * rng.uniform(0.6, 1.0)
                pts.append((px + r * math.cos(ang) / kx, py + r * math.sin(ang) / ky))
            poly = Polygon(pts)
        if not poly.is_valid:
            poly = poly.buffer(0)
        parts = list(explode_polygons(poly.intersection(area_geom)))
        if not parts:
            continue
        poly = max(parts, key=lambda p: p.area)
        out.append({"geometry": mapping(poly), "confidence": _confidence(rng), "area_m2": polygon_area_m2(poly)})
    return out
