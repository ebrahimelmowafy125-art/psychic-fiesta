from datetime import date


def _create_scan(client, headers, area_id):
    r = client.post("/api/v1/scans", headers=headers,
                    json={"area_id": area_id, "before_date": "2026-09-01", "after_date": "2026-09-06"})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def test_register_run_and_classify(client, login, area_id):
    admin = login("admin")
    scan_id = _create_scan(client, admin, area_id)
    r = client.post(f"/api/v1/scans/{scan_id}/run", headers=admin)
    assert r.status_code == 202
    status = client.get(f"/api/v1/scans/{scan_id}/status", headers=admin).get_json()
    assert status["status"] == "done", status  # eager celery in tests
    changes = client.get(f"/api/v1/scans/{scan_id}/changes?limit=500", headers=admin).get_json()["features"]
    assert changes, "mock model should produce changes"
    for f in changes:
        p = f["properties"]
        assert p["confidence"] >= 0.05  # MIN_CONFIDENCE discards the rest
        expected = "auto_accepted" if p["confidence"] >= 0.5 else "needs_review"
        assert p["status"] == expected
        assert f["geometry"]["type"] == "Polygon"
    img = client.get(f"/api/v1/scans/{scan_id}/images/after", headers=admin)
    assert img.status_code == 200 and img.mimetype == "image/png"


def test_thresholds_change_classification(client, login, area_id):
    admin = login("admin")
    r = client.put("/api/v1/settings", json={"review_threshold": 0.999, "min_confidence": 0.05}, headers=admin)
    assert r.status_code == 200
    scan_id = _create_scan(client, admin, area_id)
    client.post(f"/api/v1/scans/{scan_id}/run", headers=admin)
    feats = client.get(f"/api/v1/scans/{scan_id}/changes?limit=500", headers=admin).get_json()["features"]
    assert feats and all(f["properties"]["status"] == "needs_review" for f in feats)


def test_settings_validation_and_permissions(client, login):
    assert client.put("/api/v1/settings", json={"min_confidence": 0.2}, headers=login("user")).status_code == 403
    r = client.put("/api/v1/settings", json={"min_confidence": 0.9, "review_threshold": 0.5}, headers=login("admin"))
    assert r.status_code == 422


def test_duplicate_scan_and_bad_dates(client, login, area_id):
    admin = login("admin")
    _create_scan(client, admin, area_id)
    dup = client.post("/api/v1/scans", headers=admin,
                      json={"area_id": area_id, "before_date": "2026-09-01", "after_date": "2026-09-06"})
    assert dup.status_code == 409
    bad = client.post("/api/v1/scans", headers=admin,
                      json={"area_id": area_id, "before_date": "2026-09-06", "after_date": "2026-09-01"})
    assert bad.status_code == 422


def test_stats_and_area_upload(client, login, area_id):
    admin = login("admin")
    geo = {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[31.0, 31.0], [31.1, 31.0], [31.1, 31.1], [31.0, 31.1], [31.0, 31.0]]]}}
    r = client.post("/api/v1/areas", json={"name": "Uploaded", "geojson": geo}, headers=admin)
    assert r.status_code == 201 and r.get_json()["geometry"]["type"] == "MultiPolygon"
    assert client.post("/api/v1/areas", json={"name": "Bad", "geojson": {"type": "Point", "coordinates": [1, 2]}}, headers=admin).status_code == 422
    s = client.get("/api/v1/stats", headers=admin)
    assert s.status_code == 200 and "per_week" in s.get_json()
