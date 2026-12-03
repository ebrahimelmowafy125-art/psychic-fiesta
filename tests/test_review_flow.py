def _review(client, headers, cid, decision="confirm", note=None):
    return client.post(f"/api/v1/changes/{cid}/review", json={"decision": decision, "note": note}, headers=headers)


def test_queue_contains_only_needs_review(client, login, make_change):
    low, _ = make_change(0.3, "needs_review")
    make_change(0.9, "auto_accepted")
    r = client.get("/api/v1/review/queue", headers=login("user"))
    assert r.status_code == 200
    assert [c["id"] for c in r.get_json()["items"]] == [low]
    assert r.get_json()["meta"]["total"] == 1


def test_review_and_queue_need_a_login(client, make_change):
    cid, _ = make_change()
    assert _review(client, {}, cid).status_code == 401
    assert client.get("/api/v1/review/queue").status_code == 401


def test_confirm_creates_notifications_and_history(client, login, make_change):
    cid, _ = make_change(0.3)
    r = _review(client, login("user"), cid, "confirm", "Looks like a new building")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "confirmed"
    assert body["reviews"][0]["note"] == "Looks like a new building"
    n = client.get("/api/v1/notifications", headers=login("admin")).get_json()
    assert n["meta"]["unread_count"] == 1
    assert n["items"][0]["change_id"] == cid


def test_reject_hides_from_map_by_default(client, login, make_change):
    cid, scan_id = make_change(0.3)
    assert _review(client, login("user"), cid, "reject").status_code == 200
    h = login("admin")
    default = client.get(f"/api/v1/scans/{scan_id}/changes", headers=h).get_json()
    assert default["features"] == []
    shown = client.get(f"/api/v1/scans/{scan_id}/changes?include_rejected=true", headers=h).get_json()
    assert len(shown["features"]) == 1
    # a reject creates no notification
    assert client.get("/api/v1/notifications", headers=h).get_json()["meta"]["total"] == 0


def test_cannot_review_twice(client, login, make_change):
    cid, _ = make_change()
    h = login("user")
    assert _review(client, h, cid, "confirm").status_code == 200
    assert _review(client, h, cid, "reject").status_code == 409


def test_invalid_decision(client, login, make_change):
    cid, _ = make_change()
    r = _review(client, login("user"), cid, "maybe")
    assert r.status_code == 422


def test_mark_notification_read(client, login, make_change):
    cid, _ = make_change()
    _review(client, login("admin"), cid, "confirm")
    h = login("user")
    nid = client.get("/api/v1/notifications", headers=h).get_json()["items"][0]["id"]
    assert client.post(f"/api/v1/notifications/{nid}/read", headers=h).get_json()["is_read"] is True
    assert client.get("/api/v1/notifications", headers=h).get_json()["meta"]["unread_count"] == 0
    # someone else's notification is not reachable
    other = client.get("/api/v1/notifications", headers=login("admin")).get_json()["items"][0]["id"]
    assert client.post(f"/api/v1/notifications/{other}/read", headers=h).status_code == 404
