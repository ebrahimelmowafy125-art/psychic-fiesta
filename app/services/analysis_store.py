"""File-based store for analysis results (the "handoff" folders produced by the AI / data pipeline).

No Flask, no database: everything lives under one root directory, so it is easy to test and to back up.

    <root>/<analysis_id>/            summary.json, regions.geojson, parcels.geojson, before.png, after.png, ... (read-only)
    <root>/<analysis_id>/reviews.jsonl     one JSON line per human decision (append-only)
    <root>/<analysis_id>/photos/           field photos attached to a region review
    <root>/<analysis_id>/status.json       only for analyses that are still running / failed
    <root>/ledger.jsonl                     global hash chain: every analysis and every review

Ledger hash rule (identical to the one the AI service uses for ledger_record.json):
    hash = sha256( json.dumps(record_without_hash, sort_keys=True, separators=(",", ":"), ensure_ascii=False) )
"""
import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone

GENESIS = "0" * 64
_LOCK = threading.RLock()
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

# Files a client may download through GET /analyses/{id}/files/{name}
PUBLIC_FILES = (
    "summary.json", "regions.geojson", "parcels.geojson", "bounds.json", "before.png", "after.png",
    "change_overlay.png", "prob_heatmap.png", "uncertainty.png", "change_prob.tif", "change_class.tif",
    "uncertainty_std.tif", "source.tif", "ledger_record.json",
)

CHANGE_TYPES = [
    (1, "urban_expansion", "توسع عمراني", [230, 57, 70, 200]),
    (2, "agri_to_urban", "تعدي على أرض زراعية", [255, 140, 0, 220]),
    (3, "vegetation_loss", "فقدان غطاء نباتي", [205, 170, 60, 200]),
    (4, "vegetation_gain", "زيادة غطاء نباتي", [56, 176, 0, 180]),
    (5, "flooding", "غمر / فيضان (بعد مطر غزير)", [0, 119, 255, 210]),
    (6, "coastal_erosion", "تآكل ساحلي", [138, 43, 226, 220]),
    (7, "coastal_accretion", "ترسيب ساحلي", [0, 200, 200, 200]),
    (8, "burn_scar", "حريق", [60, 20, 20, 220]),
    (9, "other_change", "تغيير آخر", [255, 255, 255, 170]),
    (10, "new_water_body", "مسطح مائي جديد", [0, 180, 255, 200]),
]
TRIAGE = {
    "green": {"label_ar": "ثقة عالية", "label_en": "High confidence", "color": "#22c55e",
              "meaning": "Accepted automatically; no human review needed."},
    "yellow": {"label_ar": "عينة للمراجعة", "label_en": "Spot check", "color": "#eab308",
               "meaning": "Medium confidence; a sample is sent to a reviewer."},
    "red": {"label_ar": "محتاج مراجعة", "label_en": "Needs review", "color": "#ef4444",
            "meaning": "Low confidence, large or contradictory change; a person must decide."},
}
TRIAGE_REASONS = {
    "high_confidence": ("ثقة عالية", "High confidence"),
    "medium_confidence": ("ثقة متوسطة", "Medium confidence"),
    "low_confidence": ("ثقة منخفضة", "Low confidence"),
    "sources_disagree": ("المصادر مختلفة (أقمار S1/S2)", "Data sources disagree"),
    "large_change": ("تغيير كبير المساحة", "Large change"),
    "rule_based_detection": ("اتكشف بقاعدة مؤشرات (مفيش احتمال متعاير)", "Rule-based detection"),
    "no_confidence": ("مفيش درجة ثقة", "No confidence score"),
}
REVIEW_STATUS = ("pending", "auto_accepted", "not_sampled", "accepted", "rejected", "edited")
DECISIONS = ("accept", "reject", "edit")
VALID_PCT_WARN = 0.7


class StoreError(Exception):
    """Message is safe to show to the API client. `code` is the HTTP status the API layer should use."""

    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_hash(record):
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def check_id(analysis_id):
    if not isinstance(analysis_id, str) or not _ID_RE.match(analysis_id):
        raise StoreError("Invalid analysis id.", 404)
    return analysis_id


def region_analysis_id(region_id):
    """'751fef68514e-r0007' -> '751fef68514e'"""
    if not isinstance(region_id, str) or "-r" not in region_id:
        raise StoreError("Region not found.", 404)
    return check_id(region_id.rsplit("-r", 1)[0])


# --------------------------------------------------------------------------------------- the store
class AnalysisStore:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    # ---- paths
    def dir(self, analysis_id):
        path = os.path.join(self.root, check_id(analysis_id))
        if not os.path.isdir(path):
            raise StoreError("Analysis not found.", 404)
        return path

    @property
    def ledger_path(self):
        return os.path.join(self.root, "ledger.jsonl")

    # ---- listing / reading
    def ids(self):
        out = []
        for name in os.listdir(self.root):
            if _ID_RE.match(name) and os.path.isdir(os.path.join(self.root, name)):
                out.append(name)
        return out

    def _status(self, analysis_id):
        d = self.dir(analysis_id)
        st = _read_json(os.path.join(d, "status.json"))
        if st:
            return st
        return {"status": "completed"} if os.path.isfile(os.path.join(d, "summary.json")) else {"status": "failed", "error": "No summary.json"}

    def card(self, analysis_id):
        """Small record for lists."""
        st = self._status(analysis_id)
        s = _read_json(os.path.join(self.dir(analysis_id), "summary.json"), {})
        aoi = s.get("aoi") or {}
        pending = self.pending_count(analysis_id) if st["status"] == "completed" else 0
        return {
            "analysis_id": analysis_id, "status": st["status"], "error": st.get("error"), "progress": st.get("progress"),
            "aoi_id": s.get("aoi_id") or st.get("aoi_id"), "aoi_name": s.get("aoi_name") or st.get("aoi_name"),
            "periods": s.get("periods") or st.get("periods"), "started_at": s.get("started_at") or st.get("started_at"),
            "finished_at": s.get("finished_at"), "area_ha": aoi.get("area_ha"), "valid_pct": aoi.get("valid_pct"),
            "changed_pct": aoi.get("changed_pct"), "triage_counts": s.get("triage_counts"),
            "synthetic_demo": bool(s.get("synthetic_demo", st.get("synthetic_demo", False))),
            "model_version": (s.get("model") or {}).get("version"), "review_pending": pending,
        }

    def list(self):
        cards = []
        for i in self.ids():
            try:
                cards.append(self.card(i))
            except StoreError:
                continue
        cards.sort(key=lambda c: c.get("started_at") or "", reverse=True)
        return cards

    def summary(self, analysis_id):
        d = self.dir(analysis_id)
        st = self._status(analysis_id)
        if st["status"] != "completed":
            return {**self.card(analysis_id)}
        s = _read_json(os.path.join(d, "summary.json"), {})
        valid = (s.get("aoi") or {}).get("valid_pct")
        s["warnings"] = []
        if valid is not None and valid < VALID_PCT_WARN:
            s["warnings"].append({"code": "low_valid_pct", "valid_pct": valid,
                                  "message": "Clouds or no-data cover a large part of the area; treat the result with care."})
        if s.get("synthetic_demo"):
            s["warnings"].append({"code": "synthetic_demo", "message": "Demo data: not a real analysis."})
        if (s.get("weather") or {}).get("heavy_rain_flag"):
            s["warnings"].append({"code": "heavy_rain", "message": "Heavy rain before the after-image; flooding is possible."})
        s["review_pending"] = self.pending_count(analysis_id)
        s["status"] = "completed"
        s["files_available"] = [f for f in dict.fromkeys(PUBLIC_FILES) if os.path.isfile(os.path.join(d, f))]
        return s

    def file_path(self, analysis_id, name):
        d = self.dir(analysis_id)
        if name not in PUBLIC_FILES:
            raise StoreError("File not found.", 404)
        p = os.path.join(d, name)
        if not os.path.isfile(p):
            raise StoreError("File not found.", 404)
        return p

    # ---- regions + reviews
    def reviews(self, analysis_id):
        path = os.path.join(self.dir(analysis_id), "reviews.jsonl")
        out = []
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except ValueError:
                            continue
        return out

    def _latest_reviews(self, analysis_id):
        latest = {}
        for r in self.reviews(analysis_id):
            latest[r["region_id"]] = r
        return latest

    @staticmethod
    def _legend_by_key(summary):
        legend = {item["key"]: item for item in (summary.get("legend") or [])}
        for code, key, label, color in CHANGE_TYPES:
            legend.setdefault(key, {"code": code, "key": key, "label_ar": label, "color": color})
        return legend

    def regions(self, analysis_id, triage=None, review_status=None, change_type=None, min_conf=None, max_conf=None):
        d = self.dir(analysis_id)
        if self._status(analysis_id)["status"] != "completed":
            raise StoreError("Analysis is not completed yet.", 409)
        summary = _read_json(os.path.join(d, "summary.json"), {})
        legend = self._legend_by_key(summary)
        fc = _read_json(os.path.join(d, "regions.geojson"), {"type": "FeatureCollection", "features": []})
        latest = self._latest_reviews(analysis_id)
        feats = []
        for f in fc.get("features", []):
            p = dict(f.get("properties") or {})
            rid = p.get("region_id") or f.get("id")
            p["region_id"] = rid
            rev = latest.get(rid)
            p["original_change_type"] = p.get("change_type")
            # contract values: pending | auto_accepted | not_sampled | accepted | rejected | edited
            p["review_status"] = p.get("review_status") or ("pending" if p.get("review_required") else "not_sampled")
            if rev:
                p["review_status"] = {"accept": "accepted", "reject": "rejected", "edit": "edited"}[rev["decision"]]
                p["review"] = {k: rev.get(k) for k in ("decision", "reviewer", "comment", "created_at", "photo", "evidence_photo_urls")}
                if rev["decision"] == "edit" and rev.get("edited_change_type") in legend:
                    t = legend[rev["edited_change_type"]]
                    p.update(change_type=t["key"], change_type_ar=t["label_ar"], class_code=t["code"], color=t["color"])
            # confidence may legitimately be null: keep it null, never turn it into 0
            if p.get("confidence") is not None:
                p["confidence"] = float(p["confidence"])
            p["triage_color"] = TRIAGE.get(p.get("triage"), {}).get("color")
            p["triage_reasons_ar"] = [TRIAGE_REASONS.get(r, (r, r))[0] for r in p.get("triage_reasons", [])]
            feats.append({"type": "Feature", "id": rid, "geometry": f.get("geometry"), "properties": p})

        def keep(p):
            c = p.get("confidence")
            return ((not triage or p.get("triage") in triage) and (not review_status or p["review_status"] in review_status)
                    and (not change_type or p.get("change_type") in change_type)
                    and (min_conf is None or (c is not None and c >= min_conf))
                    and (max_conf is None or (c is not None and c <= max_conf)))

        feats = [f for f in feats if keep(f["properties"])]
        return {"type": "FeatureCollection", "features": feats}

    def parcels(self, analysis_id):
        d = self.dir(analysis_id)
        fc = _read_json(os.path.join(d, "parcels.geojson"))
        if fc is None:
            return {"type": "FeatureCollection", "features": []}
        for f in fc.get("features", []):
            p = f.setdefault("properties", {})
            p["triage_color"] = TRIAGE.get(p.get("triage"), {}).get("color")
            p["triage_reasons_ar"] = [TRIAGE_REASONS.get(r, (r, r))[0] for r in p.get("triage_reasons", [])]
        return fc

    def pending_count(self, analysis_id):
        try:
            fc = self.regions(analysis_id, review_status={"pending"})
        except StoreError:
            return 0
        return len(fc["features"])

    # ---- review
    def review(self, region_id, decision, reviewer, comment="", edited_change_type=None, photo=None, evidence_photo_urls=None):
        aid = region_analysis_id(region_id)
        d = self.dir(aid)
        if decision not in DECISIONS:
            raise StoreError(f"decision must be one of {', '.join(DECISIONS)}.", 422)
        summary = _read_json(os.path.join(d, "summary.json"), {})
        legend = self._legend_by_key(summary)
        if decision == "edit" and edited_change_type not in legend:
            raise StoreError(f"edited_change_type must be one of {list(legend)}.", 422)
        with _LOCK:
            feats = _read_json(os.path.join(d, "regions.geojson"), {"features": []})["features"]
            feat = next((f for f in feats if (f.get("id") or f["properties"].get("region_id")) == region_id), None)
            if feat is None:
                raise StoreError("Region not found.", 404)
            props = feat["properties"]
            rec = {"analysis_id": aid, "region_id": region_id, "decision": decision,
                   "edited_change_type": edited_change_type if decision == "edit" else None,
                   "reviewer": reviewer, "comment": (comment or "")[:2000], "created_at": utcnow(), "photo": photo,
                   "evidence_photo_urls": list(evidence_photo_urls or [])[:10]}
            ledger_payload = {**{k: rec[k] for k in ("analysis_id", "region_id", "decision", "edited_change_type", "reviewer",
                                                     "comment", "evidence_photo_urls")},
                              "model_change_type": props.get("change_type"), "model_confidence": props.get("confidence"),
                              "photo": photo, "geometry": feat.get("geometry")}
            led = self.ledger_append("review", ledger_payload)
            rec["ledger_hash"] = led["hash"]
            with open(os.path.join(d, "reviews.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            # training data for active learning (same file name the AI service writes)
            with open(os.path.join(self.root, "review_feedback.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(ledger_payload, ensure_ascii=False) + "\n")
        return {"region": self.region(aid, region_id), "ledger_record": led}

    def region(self, analysis_id, region_id):
        for f in self.regions(analysis_id)["features"]:
            if f["id"] == region_id:
                return f
        raise StoreError("Region not found.", 404)

    def save_photo(self, region_id, data, filename):
        aid = region_analysis_id(region_id)
        d = self.dir(aid)
        ext = os.path.splitext(filename or "")[1].lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            raise StoreError("Photo must be a JPG, PNG or WEBP image.", 422)
        if len(data) > 8 * 1024 * 1024:
            raise StoreError("Photo is larger than 8 MB.", 413)
        os.makedirs(os.path.join(d, "photos"), exist_ok=True)
        name = f"{region_id}-{uuid.uuid4().hex[:8]}{ext}"
        with open(os.path.join(d, "photos", name), "wb") as fh:
            fh.write(data)
        return name

    def photo_path(self, analysis_id, name):
        if not re.match(r"^[A-Za-z0-9_.-]+$", name or ""):
            raise StoreError("Photo not found.", 404)
        p = os.path.join(self.dir(analysis_id), "photos", name)
        if not os.path.isfile(p):
            raise StoreError("Photo not found.", 404)
        return p

    # ---- ledger
    def ledger_records(self):
        out = []
        if os.path.isfile(self.ledger_path):
            with open(self.ledger_path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        out.append(json.loads(line))
        return out

    def ledger_append(self, kind, payload, record_id=None, created_at=None, extra=None):
        with _LOCK:
            recs = self.ledger_records()
            rec = {"record_id": record_id or str(uuid.uuid4()), "kind": kind, "created_at": created_at or utcnow(),
                   "payload": payload, "prev_hash": recs[-1]["hash"] if recs else GENESIS}
            if extra:
                rec["source_hash"] = extra
            rec["hash"] = record_hash(rec)
            with open(self.ledger_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            return rec

    def verify_ledger(self):
        """Walks the whole chain. Returns {valid, length, broken_at, reason}."""
        recs = self.ledger_records()
        prev = GENESIS
        for i, r in enumerate(recs):
            if r.get("prev_hash") != prev:
                return {"valid": False, "length": len(recs), "broken_at": i, "reason": "chain link does not match the previous record"}
            if record_hash(r) != r.get("hash"):
                return {"valid": False, "length": len(recs), "broken_at": i, "reason": "record content was changed"}
            prev = r["hash"]
        return {"valid": True, "length": len(recs), "broken_at": None, "reason": None, "head": prev}

    def verify_analysis_files(self, analysis_id):
        """Re-hash the delivered files and the original ledger_record.json. Returns a list of problems (empty = fine)."""
        d = self.dir(analysis_id)
        problems = []
        rec = _read_json(os.path.join(d, "ledger_record.json"))
        if rec is None:
            return ["ledger_record.json is missing"]
        if record_hash(rec) != rec.get("hash"):
            problems.append("ledger_record.json: hash does not match its content")
        for name, expected in ((rec.get("payload") or {}).get("outputs_sha256") or {}).items():
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                problems.append(f"{name}: missing")
            elif sha256_file(p) != expected:
                problems.append(f"{name}: content differs from the recorded hash")
        return problems

    def ledger(self, limit=200):
        chain = self.verify_ledger()
        recs = self.ledger_records()
        items = list(reversed(recs))[:limit]
        for r in items:
            r["title"] = self._ledger_title(r)
        return {"chain": chain, "items": items}

    def _ledger_title(self, r):
        p = r.get("payload") or {}
        if r["kind"] == "analysis":
            name = ""
            try:
                name = _read_json(os.path.join(self.dir(p["analysis_id"]), "summary.json"), {}).get("aoi_name", "")
            except StoreError:
                pass
            return f"Analysis {p.get('analysis_id')} {name}".strip()
        if r["kind"] == "review":
            return f"{p.get('reviewer')} → {p.get('decision')} {p.get('region_id')}"
        return r["kind"]

    # ---- import / registration
    def import_handoff(self, src_dir, analysis_id=None):
        """Copy a delivered folder into the store and chain it into the ledger. Idempotent."""
        summary = _read_json(os.path.join(src_dir, "summary.json"))
        if not summary or "analysis_id" not in summary:
            raise StoreError("Not an analysis folder (summary.json with analysis_id missing).", 422)
        aid = check_id(analysis_id or summary["analysis_id"])
        dest = os.path.join(self.root, aid)
        with _LOCK:
            if os.path.isdir(dest) and os.path.isfile(os.path.join(dest, "summary.json")):
                return aid, False
            os.makedirs(dest, exist_ok=True)
            for name in os.listdir(src_dir):
                s = os.path.join(src_dir, name)
                if os.path.isfile(s) and name != "review_feedback.jsonl":
                    shutil.copyfile(s, os.path.join(dest, name))
            rec = _read_json(os.path.join(dest, "ledger_record.json"))
            if rec:
                self.ledger_append("analysis", rec.get("payload", {}), record_id=rec.get("record_id"),
                                   created_at=rec.get("created_at"), extra=rec.get("hash"))
        return aid, True

    def import_all(self, packaged_root):
        """Import every sub-folder of `packaged_root` that holds a summary.json. Returns the new ids."""
        new = []
        if not os.path.isdir(packaged_root):
            return new
        for name in sorted(os.listdir(packaged_root)):
            p = os.path.join(packaged_root, name)
            if os.path.isfile(os.path.join(p, "summary.json")):
                aid, created = self.import_handoff(p)
                if created:
                    new.append(aid)
        return new

    def write_status(self, analysis_id, **fields):
        d = os.path.join(self.root, check_id(analysis_id))
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "status.json")
        cur = _read_json(path, {})
        cur.update(fields)
        _write_json(path, cur)

    def clear_status(self, analysis_id):
        p = os.path.join(self.root, check_id(analysis_id), "status.json")
        if os.path.isfile(p):
            os.remove(p)

    # ---- /meta and /models/current
    def meta(self):
        sample = None
        for i in self.ids():
            sample = _read_json(os.path.join(self.root, i, "summary.json"))
            if sample and sample.get("legend"):
                break
        legend = (sample or {}).get("legend") or [
            {"code": c, "key": k, "label_ar": a, "color": col} for c, k, a, col in CHANGE_TYPES]
        return {
            "change_types": [{**item, "color_hex": "#%02x%02x%02x" % tuple(item["color"][:3]), "opacity": round(item["color"][3] / 255, 2)}
                             for item in legend],
            "triage": [{"key": k, **v} for k, v in TRIAGE.items()],
            "triage_reasons": [{"key": k, "label_ar": v[0], "label_en": v[1]} for k, v in TRIAGE_REASONS.items()],
            "decisions": list(DECISIONS),
            "thresholds": {"valid_pct_warning": VALID_PCT_WARN},
            "null_confidence_display": "—",
        }

    def model_current(self):
        """Same keys as the AI service's GET /v1/models/current (cd_config, water_config, cd_metrics, water_metrics)
        when a cached copy exists; otherwise built from the newest real analysis summary."""
        cached = _read_json(os.path.join(self.root, "model_current.json"))
        newest = None
        for c in self.list():
            if c["status"] == "completed" and not c["synthetic_demo"]:
                newest = _read_json(os.path.join(self.root, c["analysis_id"], "summary.json"), {})
                if newest.get("model"):
                    break
                newest = None
        if not cached and not newest:
            return {"available": False}
        m = (newest or {}).get("model") or {}
        out = {
            "available": True, "version": m.get("version") or ((cached or {}).get("cd_config") or {}).get("model_version"),
            "threshold": m.get("threshold"), "temperature": m.get("temperature"), "ensemble_size": m.get("ensemble_size"),
            "mc_samples": m.get("mc_samples"), "normalization": m.get("normalization"), "water_model": m.get("water_model"),
            "weights_sha256": m.get("weights_sha256"), "test_metrics": m.get("test_metrics"),
            "triage_thresholds": (newest or {}).get("triage_thresholds"),
            "cd_config": (cached or {}).get("cd_config"), "water_config": (cached or {}).get("water_config"),
            "cd_metrics": (cached or {}).get("cd_metrics"), "water_metrics": (cached or {}).get("water_metrics"),
            "notes": "Metrics are measured on the held-out test cities of the training data, not on every area in Egypt.",
        }
        if out["test_metrics"] is None and out["cd_metrics"]:
            out["test_metrics"] = (out["cd_metrics"] or {}).get("test")
        return out

    def cache_model_current(self, data):
        _write_json(os.path.join(self.root, "model_current.json"), data)
