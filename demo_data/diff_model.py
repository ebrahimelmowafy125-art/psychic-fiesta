"""Stand-in 'model' for testing the whole EarthSignal loop over HTTP (MODEL_BACKEND=http).

It is NOT a neural network: it just measures how different the two images are, pixel by pixel,
and answers with a change_probability_map (option B in docs/MODEL_CONTRACT.md).
Your real Siamese U-Net replaces `predict_map()` and nothing else.

Run (inside the backend venv, which already has flask/numpy/Pillow):
    python demo_data/diff_model.py   # from backend/ ; listens on http://localhost:8000
"""
import base64
import io
import os

import numpy as np
from PIL import Image, ImageFilter

STORAGE = os.getenv("IMAGE_STORAGE_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "storage", "images"))
OUT_WIDTH = 256  # the backend turns every pixel above the threshold into a polygon; keep the map small


def _load(img):
    if img.get("image_base64"):
        return Image.open(io.BytesIO(base64.b64decode(img["image_base64"]))).convert("RGB")
    return Image.open(os.path.join(STORAGE, img["image_path"])).convert("RGB")


def predict_map(before: Image.Image, after: Image.Image) -> np.ndarray:
    """Return a 2-D array (row 0 = north) with values 0..1 = how likely each pixel changed."""
    b = np.asarray(before.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32)
    a = np.asarray(after.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32)
    diff = np.abs(a - b).mean(axis=2) / 255.0
    diff = np.clip(diff - np.median(diff), 0, None)          # ignore the overall brightness shift between dates
    prob = np.clip(diff * 5.0, 0, 1)
    h = max(1, round(prob.shape[0] * OUT_WIDTH / prob.shape[1]))
    small = Image.fromarray((prob * 255).astype(np.uint8)).resize((OUT_WIDTH, h), Image.BOX)
    return np.asarray(small, dtype=np.float32) / 255.0


def handle(body: dict) -> dict:
    before, after = _load(body["before"]), _load(body["after"])
    if before.size != after.size:
        after = after.resize(before.size)
    prob = predict_map(before, after)
    bounds = body["after"].get("bounds") or body["area"]["bounds"]
    return {"model_version": "diff-test-0", "change_probability_map": np.round(prob, 3).tolist(), "bounds": bounds}


if __name__ == "__main__":
    from flask import Flask, jsonify, request

    app = Flask(__name__)

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.post("/predict")
    def predict():
        return jsonify(handle(request.get_json()))

    app.run(host="0.0.0.0", port=8000)
