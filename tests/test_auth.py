def test_login_success_and_me(client, login):
    headers = login("admin")
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200
    assert r.get_json()["role"] == "admin"
    assert "password_hash" not in r.get_json()


def test_login_wrong_password(client, users):
    r = client.post("/api/v1/auth/login", json={"email": "admin@test.local", "password": "nope-nope"})
    assert r.status_code == 401
    assert r.get_json()["code"] == 401


def test_login_validation_error_shape(client):
    r = client.post("/api/v1/auth/login", json={"email": "not-an-email"})
    assert r.status_code == 422
    assert "errors" in r.get_json()


def test_protected_endpoints_need_token(client):
    for path in ("/api/v1/areas", "/api/v1/scans", "/api/v1/changes", "/api/v1/stats", "/api/v1/notifications"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.get_json()["code"] == 401


def test_refresh_token(client, users):
    r = client.post("/api/v1/auth/login", json={"email": "user@test.local", "password": "Passw0rd!x"})
    refresh = r.get_json()["refresh_token"]
    r2 = client.post("/api/v1/auth/refresh", headers={"Authorization": f"Bearer {refresh}"})
    assert r2.status_code == 200 and r2.get_json()["access_token"]
    # an access token must not work as a refresh token
    access = r.get_json()["access_token"]
    assert client.post("/api/v1/auth/refresh", headers={"Authorization": f"Bearer {access}"}).status_code == 401


def test_only_admin_manages_users(client, login):
    body = {"email": "new@test.local", "password": "Sup3rSecret!", "role": "admin"}
    assert client.post("/api/v1/users", json=body, headers=login("user")).status_code == 403
    r = client.post("/api/v1/users", json=body, headers=login("admin"))
    assert r.status_code == 201 and r.get_json()["role"] == "admin"
    assert client.post("/api/v1/users", json=body, headers=login("admin")).status_code == 409


def test_disabled_user_loses_access(client, login, users):
    admin = login("admin")
    user = login("user")
    assert client.patch(f"/api/v1/users/{users['user']}", json={"is_active": False}, headers=admin).status_code == 200
    assert client.get("/api/v1/areas", headers=user).status_code == 401


# ---------------------------------------------------------------- public sign-up
_NEW = {"name": "Nour", "email": "Nour@Test.Local", "password": "Passw0rd!x"}


def test_register_creates_a_plain_user_and_signs_in(client):
    r = client.post("/api/v1/auth/register", json=_NEW)
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["user"]["role"] == "user" and body["user"]["email"] == "nour@test.local"
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and "password_hash" not in me.get_json()
    again = client.post("/api/v1/auth/login", json={"email": "nour@test.local", "password": "Passw0rd!x"})
    assert again.status_code == 200


def test_register_ignores_a_requested_role(client):
    r = client.post("/api/v1/auth/register", json={**_NEW, "role": "admin"})
    assert r.status_code == 201 and r.get_json()["user"]["role"] == "user"


def test_register_rejects_duplicates_and_weak_input(client):
    assert client.post("/api/v1/auth/register", json=_NEW).status_code == 201
    assert client.post("/api/v1/auth/register", json={**_NEW, "email": "nour@test.local"}).status_code == 409
    assert client.post("/api/v1/auth/register", json={**_NEW, "email": "a@test.local", "password": "short"}).status_code == 422
    assert client.post("/api/v1/auth/register", json={**_NEW, "email": "b@test.local", "name": ""}).status_code == 422
    assert client.post("/api/v1/auth/register", json={"name": "X", "email": "pw@test.local", "password": "pw@test.local"}).status_code == 422


def test_register_can_be_turned_off(client, app):
    app.config["ALLOW_REGISTRATION"] = False
    try:
        assert client.post("/api/v1/auth/register", json=_NEW).status_code == 403
    finally:
        app.config["ALLOW_REGISTRATION"] = True
