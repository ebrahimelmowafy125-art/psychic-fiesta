"""First-run data.

Always: one admin user + the monitored zone (Nile Delta outline - a coarse placeholder, replace it with a precise GeoJSON).
With --demo / SEED_DEMO=true: also fake users, a demo region, 4 synthetic scans and ~30 simulated changes.
"""
from datetime import date, timedelta

from flask import current_app
from sqlalchemy import func, select, update

from .extensions import db
from .geo_types import encode
from .models import Area, AreaKind, Change, ChangeStatus, Decision, Notification, Role, User
from .services.geo import area_km2, default_area_geometry, default_domain_geometry
from .services.review import apply_review
from .services.scan_processor import process_scan
from .services.scans import register_scan


def _wipe():
    for table in reversed(db.metadata.sorted_tables):
        db.session.execute(table.delete())
    db.session.commit()


def _user(email, name, role, password):
    u = User(email=email, name=name, role=role)
    u.set_password(password)
    db.session.add(u)
    return u


def run_seed(reset=False, if_empty=False, demo=None, log=print):
    cfg = current_app.config
    demo = cfg["SEED_DEMO"] if demo is None else demo
    if if_empty and db.session.scalar(select(func.count(User.id))) > 0:
        log("Database already has data - skipping seed.")
        return False
    if reset:
        _wipe()

    admin = _user(cfg["SEED_ADMIN_EMAIL"], "Administrator", Role.ADMIN, cfg["SEED_ADMIN_PASSWORD"])
    zone = default_domain_geometry()
    db.session.add(Area(
        name="Nile Delta", kind=AreaKind.DOMAIN, area_km2=area_km2(zone), geometry=encode(zone),
        description="Monitored zone. Coarse placeholder outline - upload a precise GeoJSON in Admin -> Areas.",
    ))
    db.session.commit()
    log(f"Created admin {admin.email} and the Nile Delta monitored zone.")
    if demo:
        _seed_demo(admin, log)
    return True


def _seed_demo(admin, log):
    cfg = current_app.config
    demo_user = _user("user@earthsignal.local", "Demo User", Role.USER, cfg["SEED_USER_PASSWORD"])
    geom = default_area_geometry()
    area = Area(name="New Damietta (demo)", kind=AreaKind.AOI, area_km2=area_km2(geom), geometry=encode(geom),
                created_by_id=admin.id, description="Demo region with synthetic imagery and simulated detections.")
    db.session.add(area)
    db.session.commit()

    # The demo always uses synthetic imagery + the mock model, whatever the env says.
    keys = ("MODEL_BACKEND", "MOCK_MODEL_DELAY_SECONDS", "IMAGERY_PROVIDER")
    saved = {k: cfg[k] for k in keys}
    cfg["MODEL_BACKEND"], cfg["MOCK_MODEL_DELAY_SECONDS"], cfg["IMAGERY_PROVIDER"] = "mock", 0, "placeholder"
    try:
        today = date.today()
        scans = []
        for k in (3, 2, 1, 0):
            after = today - timedelta(days=5 * k)
            scan = register_scan(area, after - timedelta(days=5), after)
            n = process_scan(scan.id)
            log(f"  demo scan {scan.before_date} -> {scan.after_date}: {n} changes")
            scans.append(scan)
    finally:
        cfg.update(saved)

    old_ids = [s.id for s in scans[:-1]]
    pending = db.session.scalars(
        select(Change).where(Change.scan_id.in_(old_ids), Change.status == ChangeStatus.NEEDS_REVIEW).order_by(Change.id)
    ).all()
    for i, ch in enumerate(pending[:5]):
        if i < 3:
            apply_review(ch, demo_user, Decision.CONFIRM, "Visible new structure in the after image.")
        else:
            apply_review(ch, demo_user, Decision.REJECT, "Seasonal soil change, not construction.")
    older = [s.id for s in scans[:-2]]
    db.session.execute(update(Notification).where(Notification.scan_id.in_(older)).values(is_read=True))
    db.session.commit()
    log("Demo data created. Login: user@earthsignal.local")
