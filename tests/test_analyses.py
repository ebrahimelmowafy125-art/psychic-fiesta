"""Analysis results API + store. Uses the three delivered folders in demo_data/handoffs (2 real, 1 synthetic)."""
import os
import shutil

import pytest

from app.services.analysis_store import AnalysisStore

NC = "751fef68514e"       # New Administrative Capital (real run)
SYN = "65a00b99425a"      # synthetic demo
HANDOFFS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "demo_data", "handoffs")


@pytest.fixture(autouse=True)
def fresh_store(app):
    root = app.config["ANALYSES_DIR"]
    shutil.rmtree(root, ignore_errors=True)
    app.extensions.pop("analysis_store", None)
    AnalysisStore(root).import_all(HANDOFFS)
    yield
    shutil.rmtree(root, ignore_errors=True)


def test_requires_login(client):
    assert client.get("/api/v1/analyses").status_code == 401


def test_list_and_summary(client, login):
    h = login("user")
    items = client.get("/api/v1/analyses", headers=h).get_json()["items"]
    assert {i["analysis_id"] for i in items} == {NC, SYN, "23812b7163c9"}
    s = client.get(f"/api/v1/analyses/{NC}", headers=h).get_json()
    assert s["synthetic_demo"] is False and s["status"] == "completed"
    assert s["model"]["version"].startswith("earthsignal-cd")
    syn = client.get(f"/api/v1/analyses/{SYN}", headers=h).get_json()
    assert syn["synthetic_demo"] is True and any(w["code"] == "synthetic_demo" for w in syn["warnings"])


def test_unknown_and_traversal(client, login):
    h = login("user")
    assert client.get("/api/v1/analyses/nope1234", headers=h).status_code == 404
    assert client.get(f"/api/v1/analyses/{NC}/files/..%2f..%2fetc%2fpasswd", headers=h).status_code == 404
    assert client.get(f"/api/v1/analyses/{NC}/files/notes.txt", headers=h).status_code == 404


def test_files_are_served(client, login):
    h = login("user")
    r = client.get(f"/api/v1/analyses/{NC}/files/before.png", headers=h)
    assert r.status_code == 200 and r.mimetype == "image/png"
    b = client.get(f"/api/v1/analyses/{NC}/files/bounds.json", headers=h).get_json()
    assert len(b["bounds"]) == 2


def test_regions_filters(client, login):
    h = login("user")
    allr = client.get(f"/api/v1/analyses/{NC}/regions", headers=h).get_json()["features"]
    red = client.get(f"/api/v1/analyses/{NC}/regions?triage=red", headers=h).get_json()["features"]
    assert len(allr) == 42 and 0 < len(red) < len(allr)
    assert all(f["properties"]["triage"] == "red" for f in red)
    needs = client.get(f"/api/v1/analyses/{NC}/regions?review_required=true", headers=h).get_json()["features"]
    assert all(f["properties"]["review_required"] for f in needs)


def test_review_flow_and_ledger(client, login):
    h = login("user")
    rid = f"{NC}-r0001"
    r = client.post(f"/api/v1/regions/{rid}/review", json={"decision": "accept", "comment": "site visit"}, headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["region"]["properties"]["review_status"] == "accepted"
    r = client.post(f"/api/v1/regions/{NC}-r0002/review", json={"decision": "edit", "edited_change_type": "agri_to_urban"}, headers=h)
    assert r.get_json()["region"]["properties"]["change_type"] == "agri_to_urban"
    # validation
    assert client.post(f"/api/v1/regions/{NC}-r0003/review", json={"decision": "edit"}, headers=h).status_code == 422
    assert client.post(f"/api/v1/regions/{NC}-r0003/review", json={"decision": "edit", "edited_change_type": "x"}, headers=h).status_code == 422
    assert client.post(f"/api/v1/regions/{NC}-r9999/review", json={"decision": "accept"}, headers=h).status_code == 404
    led = client.get("/api/v1/ledger", headers=h).get_json()
    assert led["valid"] is True and led["length"] == 5 and led["records"][0]["kind"] == "review"
    # reviewing must not break the delivered files' hashes
    assert client.get(f"/api/v1/analyses/{NC}/verify", headers=h).get_json()["ok"] is True
    q = client.get("/api/v1/analyses/review-queue", headers=h).get_json()
    assert all(f["properties"]["review_status"] == "pending" for f in q["features"])


def test_ledger_detects_tampering(app, client, login):
    h = login("user")
    path = AnalysisStore(app.config["ANALYSES_DIR"]).ledger_path
    text = open(path, encoding="utf-8").read().replace('"aoi_id":"new_capital"', '"aoi_id":"changed"')
    open(path, "w", encoding="utf-8").write(text)
    led = client.get("/api/v1/ledger", headers=h).get_json()
    assert led["valid"] is False and led["first_invalid_index"] is not None


def test_meta_and_model(client, login):
    h = login("user")
    m = client.get("/api/v1/meta", headers=h).get_json()
    assert len(m["change_types"]) == 10 and {t["key"] for t in m["triage"]} == {"green", "yellow", "red"}
    mc = client.get("/api/v1/models/current", headers=h).get_json()
    assert mc["available"] and mc["test_metrics"]["f1"] > 0


POLY = {"type": "Polygon", "coordinates": [[[31.70, 30.00], [31.78, 30.00], [31.78, 30.05], [31.70, 30.05], [31.70, 30.00]]]}


def test_create_packaged_and_validation(client, login):
    h = login("user")
    body = {"aoi": POLY, "before": "2019-01-01/2019-03-31", "after": "2026-01-01/2026-03-31"}
    r = client.post("/api/v1/analyses", json=body, headers=h)
    assert r.status_code == 200 and r.get_json()["analysis_id"] == NC and r.get_json()["mode"] == "packaged"
    bad = client.post("/api/v1/analyses", json={**body, "before": "2026-02-01/2026-03-01"}, headers=h)
    assert bad.status_code == 422
    far = {"type": "Polygon", "coordinates": [[[25.0, 25.0], [25.1, 25.0], [25.1, 25.1], [25.0, 25.1], [25.0, 25.0]]]}
    assert client.post("/api/v1/analyses", json={**body, "aoi": far}, headers=h).status_code == 503


def test_parcels_pdf(client, login):
    h = login("user")
    r = client.get(f"/api/v1/analyses/{NC}/parcels/report.pdf", headers=h)
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
