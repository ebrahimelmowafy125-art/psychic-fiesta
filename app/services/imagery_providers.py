"""Satellite scene catalogue + preview download.

* planetary   - REAL Sentinel-2 L2A from Microsoft Planetary Computer (STAC search + data API, no key needed).
* placeholder - offline synthetic scenes on a fixed 5-day grid (demo / tests).
"""
import os
import zlib
from datetime import date, datetime, timedelta, timezone
from io import BytesIO

import requests
from flask import current_app
from PIL import Image

from .geo import extent_meters

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
DATA_URL = "https://planetarycomputer.microsoft.com/api/data/v1"
COLLECTION = "sentinel-2-l2a"
HEADERS = {"User-Agent": "EarthSignal/1.0 (change-detection)"}
MIN_COVERAGE = 0.98  # a scene must cover at least this share of the region


class ImageryError(RuntimeError):
    """The catalogue or the download service failed (network, rate limit, no data...)."""


def provider_name() -> str:
    return current_app.config["IMAGERY_PROVIDER"].lower()


def _scene(sid, dt, cloud, tile, provider, platform=None):
    return {"id": sid, "datetime": dt.isoformat(), "date": dt.date().isoformat(), "cloud_cover": round(float(cloud), 1),
            "tile": tile, "platform": platform, "provider": provider}


# ------------------------------------------------------------------ placeholder
def placeholder_scene(d: date):
    cloud = zlib.crc32(d.isoformat().encode()) % 45
    return _scene(f"placeholder-{d.isoformat()}", datetime(d.year, d.month, d.day, 8, 45, tzinfo=timezone.utc),
                  cloud, "DEMO", "placeholder", "demo")


def _placeholder_search(start: date, end: date, max_cloud: float):
    out, d = [], end
    while d >= start:
        if d.toordinal() % 5 == 0:  # fixed 5-day grid
            s = placeholder_scene(d)
            if s["cloud_cover"] <= max_cloud:
                out.append(s)
        d -= timedelta(days=1)
    return out


# ------------------------------------------------------------------ planetary computer
def _feature_to_scene(f):
    p = f["properties"]
    dt = datetime.fromisoformat(p["datetime"].replace("Z", "+00:00"))
    return _scene(f["id"], dt, p.get("eo:cloud_cover", 0), p.get("s2:mgrs_tile"), "planetary", p.get("platform"))


def _stac_search(aoi, start: date, end: date, max_cloud: float, limit=200):
    minx, miny, maxx, maxy = aoi.bounds
    body = {
        "collections": [COLLECTION],
        "bbox": [minx, miny, maxx, maxy],
        "datetime": f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z",
        "query": {"eo:cloud_cover": {"lte": max_cloud}},
        "sortby": [{"field": "datetime", "direction": "desc"}],
        "limit": limit,
    }
    try:
        r = requests.post(f"{STAC_URL}/search", json=body, headers=HEADERS, timeout=30)
        r.raise_for_status()
        features = r.json().get("features", [])
    except (requests.RequestException, ValueError) as e:
        raise ImageryError(f"Imagery catalogue unreachable ({e}). Check your internet connection.") from e
    from shapely.geometry import shape

    out = []
    for f in features:
        try:
            footprint = shape(f["geometry"])
            if aoi.area and footprint.intersection(aoi).area / aoi.area < MIN_COVERAGE:
                continue  # scene only partly covers the region
            out.append(_feature_to_scene(f))
        except Exception:  # malformed feature - skip it
            continue
    return out


def _stac_get(scene_id):
    try:
        r = requests.get(f"{STAC_URL}/collections/{COLLECTION}/items/{scene_id}", headers=HEADERS, timeout=30)
        if r.status_code == 404:
            raise ImageryError(f"Scene {scene_id} was not found in the catalogue.")
        r.raise_for_status()
        return _feature_to_scene(r.json())
    except (requests.RequestException, ValueError) as e:
        raise ImageryError(f"Imagery catalogue unreachable ({e}).") from e


# ------------------------------------------------------------------ public API
def search_scenes(aoi, start: date, end: date, max_cloud: float):
    """Scenes covering the region, newest first."""
    if provider_name() == "placeholder":
        return _placeholder_search(start, end, max_cloud)
    return _stac_search(aoi, start, end, max_cloud)


def get_scene(scene_id: str):
    if scene_id.startswith("placeholder-"):
        try:
            return placeholder_scene(date.fromisoformat(scene_id[len("placeholder-"):]))
        except ValueError as e:
            raise ImageryError("Invalid placeholder scene id.") from e
    return _stac_get(scene_id)


def pick_scene(scenes, target: date, prefer_tile=None):
    """Nearest-in-time scene, lightly penalising clouds; prefers the same MGRS tile (consistent geometry)."""
    pool = [s for s in scenes if prefer_tile and s.get("tile") == prefer_tile] or list(scenes)
    if not pool:
        return None
    return min(pool, key=lambda s: abs((date.fromisoformat(s["date"]) - target).days) + s["cloud_cover"] / 25.0)


def preview_size(bounds, m_per_px=10.0, max_side=1536, min_side=256):
    wm, hm = extent_meters(bounds)
    w, h = wm / m_per_px, hm / m_per_px
    k = min(1.0, max_side / max(w, h))
    return int(max(min_side, w * k)), int(max(min_side, h * k))


def download_preview(scene_id: str, bounds, dest_path: str):
    """Render a true-colour (TCI) PNG of `bounds` from a Sentinel-2 scene and save it to dest_path."""
    minx, miny, maxx, maxy = bounds
    w, h = preview_size(bounds)
    url = f"{DATA_URL}/item/bbox/{minx:.6f},{miny:.6f},{maxx:.6f},{maxy:.6f}/{w}x{h}.png"
    params = {"collection": COLLECTION, "item": scene_id, "assets": "visual", "asset_bidx": "visual|1,2,3", "nodata": "0"}
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=180)
    except requests.RequestException as e:
        raise ImageryError(f"Imagery download failed ({e}).") from e
    if r.status_code != 200:
        raise ImageryError(f"Imagery download failed (HTTP {r.status_code}): {r.text[:200]}")
    try:
        img = Image.open(BytesIO(r.content))
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (0, 0, 0))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
    except Exception as e:
        raise ImageryError("The imagery service returned something that is not an image.") from e
    if img.getbbox() is None:
        raise ImageryError("The scene returned an empty (all-black) image for this region. Try another date.")
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    img.save(dest_path, "PNG", optimize=True)
