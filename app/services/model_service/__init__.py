from flask import current_app

from .base import AreaRef, DetectedChange, ImageRef, ModelResult, ModelService, ModelServiceError


def get_model_service() -> ModelService:
    """Factory driven by the MODEL_BACKEND env var: 'mock' (default) or 'http'."""
    backend = current_app.config["MODEL_BACKEND"].lower()
    if backend == "mock":
        from .mock import MockModelService

        return MockModelService()
    if backend == "http":
        from .http import HttpModelService

        return HttpModelService()
    raise ModelServiceError(f"Unknown MODEL_BACKEND '{backend}' (expected 'mock' or 'http').")


__all__ = ["AreaRef", "DetectedChange", "ImageRef", "ModelResult", "ModelService", "ModelServiceError", "get_model_service"]
