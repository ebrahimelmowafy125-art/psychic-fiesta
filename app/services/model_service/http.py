import base64
import os

import requests
from flask import current_app
from shapely.geometry import mapping, shape

from ..geo import explode_polygons, polygon_area_m2
from ..settings_service import get_settings
from .base import DetectedChange, ModelResult, ModelService, ModelServiceError
from .postprocess import probability_map_to_changes


def _image_payload(img, send_images):
    payload = {
        "date": img.date.isoformat(),
        "image_path": img.rel_path,
        "tiles": img.tiles,
        "bounds": img.bounds,
    }
    if send_images and os.path.exists(img.path):
        with open(img.path, "rb") as fh:
            payload["image_base64"] = base64.b64encode(fh.read()).decode()
    return payload


class HttpModelService(ModelService):
    """POST {MODEL_URL}/predict  (see docs/MODEL_CONTRACT.md for the exact payloads)."""

    def predict(self, before_image, after_image, area):
        cfg = current_app.config
        body = {
            "area": {"id": area.id, "name": area.name, "geometry": area.geometry, "bounds": area.bounds},
            "before": _image_payload(before_image, cfg["MODEL_SEND_IMAGES"]),
            "after": _image_payload(after_image, cfg["MODEL_SEND_IMAGES"]),
            "pixel_threshold": get_settings()["min_confidence"],
        }
        url = cfg["MODEL_URL"].rstrip("/") + "/predict"
        try:
            resp = requests.post(url, json=body, timeout=cfg["MODEL_TIMEOUT_SECONDS"])
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            raise ModelServiceError(f"Model service request failed: {e}") from e
        except ValueError as e:
            raise ModelServiceError("Model service returned invalid JSON.") from e
        return self._parse(data, body)

    @staticmethod
    def _parse(data, body):
        if not isinstance(data, dict):
            raise ModelServiceError("Model response must be a JSON object.")
        changes = []
        if "changes" in data:
            for i, c in enumerate(data["changes"]):
                try:
                    geom = shape(c["geometry"])
                    conf = float(c["confidence"])
                except Exception as e:
                    raise ModelServiceError(f"Invalid change at index {i}: {e}") from e
                if not 0 <= conf <= 1:
                    raise ModelServiceError(f"Change {i}: confidence {conf} outside 0..1.")
                for poly in explode_polygons(geom):
                    given = c.get("area_m2")
                    area = float(given) if given is not None and geom.geom_type == "Polygon" else polygon_area_m2(poly)
                    changes.append(DetectedChange(geometry=mapping(poly), confidence=conf, area_m2=area))
        elif "change_probability_map" in data:
            bounds = data.get("bounds") or body["after"].get("bounds") or body["area"]["bounds"]
            try:
                changes = probability_map_to_changes(
                    data["change_probability_map"], bounds, body["pixel_threshold"]
                )
            except ValueError as e:
                raise ModelServiceError(str(e)) from e
        else:
            raise ModelServiceError("Model response needs either 'changes' or 'change_probability_map'.")
        return ModelResult(changes=changes, model_version=data.get("model_version"))
