"""Placeholder satellite-like imagery for dev/mock mode (no real data needed).

The "after" image has the mock model's change polygons painted in, so the
before/after viewer shows something consistent with the detections."""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from shapely.geometry import shape

from .geo import extent_meters
from .model_service.layout import generate_layout, layout_seed

WIDTH = 1024
SAND, GREEN, DGREEN = np.array([196, 176, 130]), np.array([84, 124, 64]), np.array([48, 84, 44])
URBAN, WATER, CONCRETE, SOIL = np.array([150, 148, 144]), np.array([38, 82, 118]), np.array([186, 180, 170]), np.array([156, 124, 92])


def _fbm(rng, h, w, scales=(160, 64, 24, 8), weights=(0.45, 0.3, 0.17, 0.08)):
    total = np.zeros((h, w), dtype=np.float32)
    for s, wt in zip(scales, weights):
        g = rng.random((max(2, h // s + 2), max(2, w // s + 2))).astype(np.float32)
        img = Image.fromarray((g * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
        total += wt * np.asarray(img, dtype=np.float32) / 255
    return total


def _render_base(area_id, w, h, season):
    rng = np.random.default_rng(area_id * 7919 + 13)
    veg = _fbm(rng, h, w)
    plots = np.floor(_fbm(rng, h, w, scales=(36,), weights=(1.0,)) * 5) / 5
    urban = _fbm(rng, h, w, scales=(90, 30), weights=(0.6, 0.4))
    grain = _fbm(rng, h, w, scales=(3,), weights=(1.0,)) - 0.5
    t = np.clip((veg - 0.35) * 3.2, 0, 1)[..., None]
    img = SAND * (1 - t) + GREEN * t
    img = img * (0.88 + 0.24 * plots[..., None]) + (DGREEN - GREEN) * 0.25 * plots[..., None] * t
    u = np.clip((urban - 0.6) * 8, 0, 1)[..., None]
    img = img * (1 - u) + URBAN * u * (0.9 + 0.3 * grain[..., None] * 2)
    # sea along the north edge with a wavy coastline
    coast = (0.09 + 0.05 * _fbm(rng, 1, w, scales=(120, 30), weights=(0.7, 0.3))[0]) * h
    yy = np.arange(h, dtype=np.float32)[:, None]
    sea = np.clip((coast[None, :] - yy) / 6, 0, 1)[..., None]
    img = img * (1 - sea) + (WATER * (0.8 + 0.3 * (yy / max(coast.max(), 1))[..., None])) * sea
    img = img + grain[..., None] * 26
    srng = np.random.default_rng(season)  # season-dependent tint -> before/after differ slightly
    tint = 1 + 0.06 * (srng.random(3) - 0.5)
    shift = 1 + 0.10 * (_fbm(srng, h, w, scales=(220,), weights=(1.0,)) - 0.5)[..., None]
    return np.clip(img * tint * shift, 0, 255)


def _paint_changes(base, changes, bounds):
    h, w, _ = base.shape
    minx, miny, maxx, maxy = bounds
    mask = Image.new("L", (w, h), 0)
    soil_mask = Image.new("L", (w, h), 0)
    for i, c in enumerate(changes):
        poly = shape(c["geometry"])
        pts = [((x - minx) / (maxx - minx) * w, (maxy - y) / (maxy - miny) * h) for x, y in poly.exterior.coords]
        ImageDraw.Draw(mask if i % 2 == 0 else soil_mask).polygon(pts, fill=255)
    blur = ImageFilter.GaussianBlur(0.8)
    m = np.asarray(mask.filter(blur), dtype=np.float32)[..., None] / 255
    s = np.asarray(soil_mask.filter(blur), dtype=np.float32)[..., None] / 255
    tex = np.random.default_rng(7).random((h, w, 1)).astype(np.float32) * 22 - 11
    base = base * (1 - m) + (CONCRETE + tex) * m
    return base * (1 - s) + (SOIL + tex) * s


def generate_pair(area, before_date, after_date, root):
    """Write before/after PNGs under root; return (before_rel, after_rel, bounds)."""
    bounds = area.bounds
    wm, hm = extent_meters(bounds)
    w = WIDTH
    h = int(min(1536, max(384, round(w * hm / wm))))
    changes = generate_layout(area.shape, layout_seed(area.id, before_date, after_date))
    before = _render_base(area.id, w, h, season=before_date.toordinal())
    after = _paint_changes(_render_base(area.id, w, h, season=after_date.toordinal()), changes, bounds)
    rel_dir = os.path.join("areas", str(area.id))
    os.makedirs(os.path.join(root, rel_dir), exist_ok=True)
    out = []
    for kind, arr, d in (("before", before, before_date), ("after", after, after_date)):
        rel = os.path.join(rel_dir, f"{before_date}_{after_date}_{kind}.png")
        Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(os.path.join(root, rel), optimize=True)
        out.append(rel)
    return out[0], out[1], bounds
