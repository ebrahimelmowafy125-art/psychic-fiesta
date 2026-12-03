"""Starts an analysis.

Two modes, chosen by the AI_SERVICE_URL setting:

* AI service configured  -> POST {AI_SERVICE_URL}/v1/analyses (the FastAPI service in /ai), poll it in a background
  thread, then download every output file into the local store so reviews / ledger stay under this backend's control.
* AI service NOT configured -> "packaged" mode: nothing is computed. If the drawn area overlaps one of the delivered
  real analyses (New Capital, Mansoura fringe, ...) that analysis is opened instead, and the answer says so.
"""
import json
import os
import threading
import time

import requests
from shapely.geometry import box, shape

from .analysis_store import StoreError, _read_json, utcnow

FILES = ("summary.json", "regions.geojson", "parcels.geojson", "bounds.json", "before.png", "after.png",
         "change_overlay.png", "prob_heatmap.png", "uncertainty.png", "change_prob.tif", "change_class.tif",
         "uncertainty_std.tif", "source.tif", "ledger_record.json")


def _bounds_box(store, analysis_id):
    b = _read_json(os.path.join(store.dir(analysis_id), "bounds.json"))
    if not b:
        return None
    (south, west), (north, east) = b["bounds"]  # file stores [[south, west], [north, east]]
    return box(west, south, east, north)


def find_packaged(store, aoi_geojson):
    """Delivered analysis whose image footprint overlaps the AOI the most. Returns (analysis_id, share_of_aoi) or (None, 0)."""
    try:
        aoi = shape(aoi_geojson)
    except Exception as e:  # noqa: BLE001
        raise StoreError(f"aoi is not a valid GeoJSON geometry: {e}", 422)
    if aoi.is_empty or not aoi.is_valid:
        raise StoreError("aoi geometry is empty or invalid.", 422)
    best, best_share = None, 0.0
    for card in store.list():
        if card["status"] != "completed" or card["synthetic_demo"]:
            continue
        fp = _bounds_box(store, card["analysis_id"])
        if fp is None:
            continue
        share = aoi.intersection(fp).area / aoi.area if aoi.area else 0.0
        if share > best_share:
            best, best_share = card["analysis_id"], share
    return best, best_share


def start_analysis(store, cfg, body):
    """Returns (http_status, dict). Raises StoreError for client mistakes."""
    aoi = body["aoi"]
    url = (cfg.get("AI_SERVICE_URL") or "").strip().rstrip("/")
    if not url:
        aid, share = find_packaged(store, aoi)
        if aid is None or share < 0.05:
            raise StoreError("The AI service is not connected and the area is outside the delivered results "
                             "(New Capital, Mansoura fringe). Set AI_SERVICE_URL to run a new analysis.", 503)
        note = ("Packaged real result opened: nothing was computed for your exact area/dates. "
                "Connect the AI service (AI_SERVICE_URL) to run live analyses.")
        if share < 0.8:
            note += f" Only {round(share * 100)}% of your area lies inside this result."
        return 200, {"analysis_id": aid, "status": "completed", "mode": "packaged", "reused": True, "note": note,
                     "poll": f"/api/v1/analyses/{aid}"}

    request_body = {k: body[k] for k in ("aoi", "before", "after") if k in body}
    for k in ("aoi_id", "aoi_name", "coastal", "parcels", "max_cloud", "mc_samples"):
        if body.get(k) is not None:
            request_body[k] = body[k]
    try:  # the AI service answers 202 immediately; we keep ITS analysis id so region ids and file hashes stay identical
        r = requests.post(f"{url}/v1/analyses", json=request_body, timeout=30)
    except requests.RequestException as e:
        raise StoreError(f"Cannot reach the AI service at {url}: {e.__class__.__name__}.", 502)
    if r.status_code >= 400:
        detail = r.text[:300]
        try:
            detail = r.json().get("detail", detail)
        except ValueError:
            pass
        raise StoreError(f"AI service refused the request ({r.status_code}): {detail}", 502 if r.status_code >= 500 else 422)
    aid = r.json()["analysis_id"]
    store.write_status(aid, status="queued", aoi_id=body.get("aoi_id"), aoi_name=body.get("aoi_name"),
                       periods={"before": body["before"], "after": body["after"]}, started_at=utcnow())
    threading.Thread(target=_run_remote, args=(store, cfg, url, aid), daemon=True).start()
    return 202, {"analysis_id": aid, "status": "queued", "mode": "ai_service", "poll": f"/api/v1/analyses/{aid}"}


def _run_remote(store, cfg, url, aid):
    timeout = float(cfg.get("AI_SERVICE_TIMEOUT", 900))
    try:
        store.write_status(aid, status="running")
        deadline = time.time() + timeout
        while True:
            st = requests.get(f"{url}/v1/analyses/{aid}", timeout=30).json()
            if st.get("status") == "completed":
                break
            if st.get("status") == "failed":
                raise RuntimeError(st.get("error") or "analysis failed")
            if time.time() > deadline:
                raise RuntimeError("timed out waiting for the AI service")
            time.sleep(float(cfg.get("AI_SERVICE_POLL_SECONDS", 3)))
        dest = store.dir(aid)
        for name in FILES:
            fr = requests.get(f"{url}/v1/analyses/{aid}/files/{name}", timeout=120)
            if fr.status_code == 200:
                with open(os.path.join(dest, name), "wb") as fh:
                    fh.write(fr.content)
        rec = _read_json(os.path.join(dest, "ledger_record.json"))
        if rec:
            store.ledger_append("analysis", rec.get("payload", {}), record_id=rec.get("record_id"),
                                created_at=rec.get("created_at"), extra=rec.get("hash"))
        try:  # model page data (metrics / calibration) for the "how accurate is it" screen
            mc = requests.get(f"{url}/v1/models/current", timeout=30)
            if mc.status_code == 200:
                store.cache_model_current(mc.json())
        except requests.RequestException:
            pass
        store.clear_status(aid)
    except Exception as e:  # noqa: BLE001 - shown to the user
        store.write_status(aid, status="failed", error=f"{type(e).__name__}: {e}"[:500])
