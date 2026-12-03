"""Run with:  cd backend && pytest   (uses a throw-away SQLite file, nothing to install)."""
import os
import tempfile
from datetime import date

_DB = os.path.join(tempfile.gettempdir(), "earthsignal_test.db")
if os.path.exists(_DB):
    os.remove(_DB)
os.environ["DATABASE_URL"] = "sqlite:///" + _DB.replace("\\", "/")  # before app imports (geo_types reads it)

import pytest
from shapely.geometry import box

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.geo_types import encode
from app.models import Area, Change, Role, Scan, User


@pytest.fixture(scope="session")
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.drop_all()
        db.create_all()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.remove()
        for table in reversed(db.metadata.sorted_tables):
            db.session.execute(table.delete())
        db.session.commit()


@pytest.fixture()
def client(app):
    return app.test_client()


def _make_user(app, role, email=None):
    with app.app_context():
        u = User(email=email or f"{role}@test.local", name=role.title(), role=role)
        u.set_password("Passw0rd!x")
        db.session.add(u)
        db.session.commit()
        return u.id


@pytest.fixture()
def users(app):
    return {r: _make_user(app, r) for r in Role.ALL}


@pytest.fixture()
def login(client, users):
    def _login(role):
        r = client.post("/api/v1/auth/login", json={"email": f"{role}@test.local", "password": "Passw0rd!x"})
        assert r.status_code == 200, r.get_json()
        return {"Authorization": f"Bearer {r.get_json()['access_token']}"}

    return _login


@pytest.fixture()
def area_id(app):
    with app.app_context():
        from shapely.geometry import MultiPolygon

        a = Area(name="Test Area", geometry=encode(MultiPolygon([box(31.64, 31.38, 31.76, 31.46)])))
        db.session.add(a)
        db.session.commit()
        return a.id


@pytest.fixture()
def make_change(app, area_id):
    def _make(confidence=0.3, status="needs_review"):
        with app.app_context():
            scan = db.session.query(Scan).first()
            if scan is None:
                scan = Scan(area_id=area_id, before_date=date(2026, 9, 1), after_date=date(2026, 9, 6),
                            before_image_path="x/b.png", after_image_path="x/a.png",
                            bounds=[31.64, 31.38, 31.76, 31.46], status="done")
                db.session.add(scan)
                db.session.commit()
            c = Change(scan_id=scan.id, geometry=encode(box(31.70, 31.41, 31.71, 31.42)),
                       area_m2=1234.5, confidence=confidence, status=status)
            db.session.add(c)
            db.session.commit()
            return c.id, scan.id

    return _make
