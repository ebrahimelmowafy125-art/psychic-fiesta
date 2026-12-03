from datetime import date, timedelta


def _feature(lon0, lat0, lon1, lat1):
    ring = [[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]
    return {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def _make_zone(client, admin):
    r = client.post("/api/v1/areas", headers=admin, json={"name": "Zone", "kind": "domain", "geojson": _feature(30.0, 30.0, 32.0, 32.0)})
    assert r.status_code == 201, r.get_json()


def test_any_user_can_draw_a_region(client, login):
    body = {"name": "Mine", "geojson": _feature(31.0, 31.0, 31.05, 31.05)}
    r = client.post("/api/v1/areas", json=body, headers=login("user"))
    assert r.status_code == 201
    assert r.get_json()["kind"] == "aoi" and 20 < r.get_json()["area_km2"] < 40


def test_only_admin_creates_zone(client, login):
    body = {"name": "Zone", "kind": "domain", "geojson": _feature(30.0, 30.0, 32.0, 32.0)}
    assert client.post("/api/v1/areas", json=body, headers=login("user")).status_code == 403
    assert client.post("/api/v1/areas", json=body, headers=login("admin")).status_code == 201


def test_region_must_be_inside_zone_and_not_too_big(client, login):
    admin = login("admin")
    _make_zone(client, admin)
    inside = client.post("/api/v1/areas", headers=admin, json={"name": "In", "geojson": _feature(31.0, 31.0, 31.05, 31.05)})
    assert inside.status_code == 201
    outside = client.post("/api/v1/areas", headers=admin, json={"name": "Out", "geojson": _feature(10.0, 10.0, 10.05, 10.05)})
    assert outside.status_code == 422 and "inside the monitored zone" in outside.get_json()["message"]
    huge = client.post("/api/v1/areas", headers=admin, json={"name": "Huge", "geojson": _feature(30.5, 30.5, 31.5, 31.5)})
    assert huge.status_code == 422 and "too large" in huge.get_json()["message"]
    tiny = client.post("/api/v1/areas", headers=admin, json={"name": "Tiny", "geojson": _feature(31.0, 31.0, 31.0001, 31.0001)})
    assert tiny.status_code == 422 and "too small" in tiny.get_json()["message"]


def test_delete_region_permissions(client, login):
    rid = client.post("/api/v1/areas", headers=login("user"),
                      json={"name": "Del", "geojson": _feature(31.0, 31.0, 31.05, 31.05)}).get_json()["id"]
    other = client.post("/api/v1/auth/register", json={"name": "Other", "email": "other@test.local", "password": "Passw0rd!x"}).get_json()
    assert client.delete(f"/api/v1/areas/{rid}", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 403
    assert client.delete(f"/api/v1/areas/{rid}", headers=login("user")).status_code == 204
    assert client.get(f"/api/v1/areas/{rid}", headers=login("admin")).status_code == 404


def test_scene_catalogue_and_analysis_flow(client, login):
    rev = login("user")
    rid = client.post("/api/v1/areas", headers=rev, json={"name": "Flow", "geojson": _feature(31.0, 31.0, 31.05, 31.05)}).get_json()["id"]
    prov = client.get("/api/v1/imagery/provider", headers=rev).get_json()
    assert prov["provider"] == "placeholder" and prov["simulated_detections"] is True

    scenes = client.get(f"/api/v1/imagery/scenes?area_id={rid}&max_cloud=100", headers=rev).get_json()["scenes"]
    assert len(scenes) >= 8
    after, before = scenes[0], scenes[2]
    assert before["date"] < after["date"]

    r = client.post("/api/v1/scans", headers=rev, json={
        "area_id": rid, "before_scene_id": before["id"], "after_scene_id": after["id"], "run": True})
    assert r.status_code == 201, r.get_json()
    scan = r.get_json()
    assert scan["before_date"] == before["date"] and scan["after_date"] == after["date"]
    status = client.get(f"/api/v1/scans/{scan['id']}/status", headers=rev).get_json()
    assert status["status"] == "done" and status["stage"] == "done" and status["is_simulated"] is True


def test_zone_is_not_analysable(client, login):
    admin = login("admin")
    _make_zone(client, admin)
    zone_id = client.get("/api/v1/areas?kind=domain", headers=admin).get_json()["items"][0]["id"]
    d = date.today()
    body = {"area_id": zone_id, "before_date": str(d - timedelta(days=10)), "after_date": str(d)}
    assert client.post("/api/v1/scans", json=body, headers=admin).status_code == 422
    assert client.get(f"/api/v1/imagery/scenes?area_id={zone_id}", headers=admin).status_code == 422


def test_scene_picking_prefers_same_tile_and_low_cloud():
    from app.services.imagery_providers import pick_scene

    mk = lambda i, d, c, t: {"id": i, "date": d, "cloud_cover": c, "tile": t}
    scenes = [mk("a", "2026-10-10", 5, "T1"), mk("b", "2026-10-10", 1, "T2"), mk("c", "2026-10-14", 0, "T1")]
    assert pick_scene(scenes, date(2026, 10, 10), prefer_tile="T1")["id"] == "a"
    assert pick_scene(scenes, date(2026, 10, 10))["id"] == "b"
    assert pick_scene([], date(2026, 10, 10)) is None
