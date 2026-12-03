"""Converts a per-pixel change probability map into polygons (used by the http backend
when the model returns `change_probability_map` instead of ready-made polygons)."""
import numpy as np
from scipy import ndimage
from shapely.geometry import box, mapping
from shapely.ops import unary_union

from ..geo import explode_polygons, polygon_area_m2
from .base import DetectedChange


def probability_map_to_changes(prob, bounds, pixel_threshold, min_pixels=1):
    arr = np.asarray(prob, dtype=float)
    if arr.ndim != 2:
        raise ValueError("change_probability_map must be a 2D array (rows x cols).")
    h, w = arr.shape
    minx, miny, maxx, maxy = bounds
    dx, dy = (maxx - minx) / w, (maxy - miny) / h
    labeled, _ = ndimage.label(arr >= pixel_threshold)
    out = []
    for lab, sl in enumerate(ndimage.find_objects(labeled), start=1):
        sub = labeled[sl] == lab
        if sub.sum() < min_pixels:
            continue
        ys, xs = np.nonzero(sub)
        ys, xs = ys + sl[0].start, xs + sl[1].start
        boxes = [box(minx + x * dx, maxy - (y + 1) * dy, minx + (x + 1) * dx, maxy - y * dy) for y, x in zip(ys, xs)]
        conf = float(arr[sl][sub].mean())
        for poly in explode_polygons(unary_union(boxes)):
            out.append(DetectedChange(geometry=mapping(poly), confidence=conf, area_m2=polygon_area_m2(poly)))
    return out
