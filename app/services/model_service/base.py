"""Model integration contract.

    predict(before_image, after_image, area) -> ModelResult

Any implementation (mock, http, or a future in-process one) only has to honour this.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional


class ModelServiceError(RuntimeError):
    """Raised when the model backend fails or returns an invalid payload."""


@dataclass
class ImageRef:
    date: date
    path: str                 # absolute path of the RGB preview PNG
    rel_path: str             # path relative to IMAGE_STORAGE_DIR
    tiles: Optional[object] = None  # opaque tile references (256x256, B2/B3/B4/B8)
    bounds: Optional[list] = None   # [minx, miny, maxx, maxy]


@dataclass
class AreaRef:
    id: int
    name: str
    geometry: dict            # GeoJSON (Multi)Polygon, EPSG:4326
    bounds: list


@dataclass
class DetectedChange:
    geometry: dict            # GeoJSON Polygon, EPSG:4326
    confidence: float         # calibrated, 0..1
    area_m2: float


@dataclass
class ModelResult:
    changes: List[DetectedChange] = field(default_factory=list)
    model_version: Optional[str] = None


class ModelService(ABC):
    @abstractmethod
    def predict(self, before_image: ImageRef, after_image: ImageRef, area: AreaRef) -> ModelResult:
        ...
