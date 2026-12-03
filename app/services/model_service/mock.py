import time

from flask import current_app
from shapely.geometry import shape

from .base import DetectedChange, ModelResult, ModelService
from .layout import generate_layout, layout_seed


class MockModelService(ModelService):
    """Returns realistic fake polygons inside the Area, including low-confidence ones."""

    def predict(self, before_image, after_image, area):
        delay = current_app.config.get("MOCK_MODEL_DELAY_SECONDS", 0)
        if delay:
            time.sleep(delay)
        seed = layout_seed(area.id, before_image.date, after_image.date)
        raw = generate_layout(shape(area.geometry), seed)
        return ModelResult(
            changes=[DetectedChange(geometry=c["geometry"], confidence=c["confidence"], area_m2=c["area_m2"]) for c in raw],
            model_version="mock-1.0",
        )
