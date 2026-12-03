import datetime as dt

import click
from sqlalchemy import select

from .extensions import db
from .models import Area, Role, User


def register_cli(app):
    @app.cli.command("init-db")
    def init_db_cmd():
        """Create tables (SQLite) or run migrations (PostgreSQL), then seed if empty."""
        from .dbinit import init_db

        init_db(app, log=click.echo)

    @app.cli.command("seed")
    @click.option("--reset", is_flag=True, help="Wipe all data first.")
    @click.option("--if-empty", is_flag=True, help="Only seed when there are no users yet.")
    @click.option("--demo", is_flag=True, help="Also create fake users, a demo region, synthetic scans and changes.")
    def seed(reset, if_empty, demo):
        """Create the admin user + Nile Delta zone (and optionally demo data)."""
        from .seed import run_seed

        run_seed(reset=reset, if_empty=if_empty, demo=True if demo else None, log=click.echo)

    @app.cli.command("create-user")
    @click.argument("email")
    @click.argument("password")
    @click.option("--role", type=click.Choice(Role.ALL), default=Role.USER)
    @click.option("--name", default="")
    def create_user(email, password, role, name):
        """Create a user."""
        user = User(email=email.lower(), name=name, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Created {role} {user.email}")

    @app.cli.command("register-scan")
    @click.option("--area-id", type=int, required=True)
    @click.option("--before", "before_date", required=True, help="YYYY-MM-DD")
    @click.option("--after", "after_date", required=True, help="YYYY-MM-DD")
    @click.option("--before-image", help="PNG path relative to IMAGE_STORAGE_DIR")
    @click.option("--after-image", help="PNG path relative to IMAGE_STORAGE_DIR")
    @click.option("--run", is_flag=True, help="Process it immediately (synchronously).")
    def register_scan_cmd(area_id, before_date, after_date, before_image, after_image, run):
        """Register an image pair that already exists (used by the data pipeline)."""
        from .services.scan_processor import process_scan
        from .services.scans import ScanRegistrationError, register_scan

        area = db.session.get(Area, area_id)
        if area is None:
            raise click.ClickException("Area not found.")
        try:
            scan = register_scan(area, dt.date.fromisoformat(before_date), dt.date.fromisoformat(after_date),
                                 before_image=before_image, after_image=after_image)
        except ScanRegistrationError as e:
            raise click.ClickException(str(e))
        click.echo(f"Registered scan {scan.id}")
        if run:
            click.echo(f"Processed: {process_scan(scan.id)} changes")

    @app.cli.command("load-testdata")
    @click.option("--no-scan", is_flag=True, help="Only create the region and copy the images; do not register/run the test scan.")
    def load_testdata_cmd(no_scan):
        """One shot: copy the test images, create the 'New Damietta' region, register the pair and run the model."""
        import json
        import os
        import shutil

        from .dbinit import init_db
        from .geo_types import encode
        from .models import AreaKind, Scan
        from .services.geo import area_km2, parse_area_geojson
        from .services.scan_processor import process_scan
        from .services.scans import ScanRegistrationError, register_scan, storage_root

        init_db(app, log=click.echo)
        src = os.path.join(os.path.dirname(app.root_path), "demo_data")
        dst = os.path.join(storage_root(), "testpack")
        os.makedirs(dst, exist_ok=True)
        for name in ("before.png", "after.png"):
            shutil.copyfile(os.path.join(src, name), os.path.join(dst, name))

        area = db.session.scalar(select(Area).where(Area.name == "New Damietta"))
        if area is None:
            with open(os.path.join(src, "new_damietta.geojson"), encoding="utf-8") as fh:
                geom = parse_area_geojson(json.load(fh))
            admin = db.session.scalar(select(User).where(User.role == Role.ADMIN))
            area = Area(name="New Damietta", kind=AreaKind.AOI, area_km2=area_km2(geom), geometry=encode(geom),
                        created_by_id=admin.id if admin else None,
                        description="Test region with a synthetic before/after pair (3 planted changes).")
            db.session.add(area)
            db.session.commit()
            click.echo("Created region New Damietta")

        if no_scan:
            click.echo("Region ready (no test scan, use real Sentinel-2 dates in Earth Map).")
            return
        d1, d2 = dt.date(2026, 10, 1), dt.date(2026, 10, 6)
        scan = db.session.scalar(select(Scan).where(Scan.area_id == area.id, Scan.before_date == d1, Scan.after_date == d2))
        if scan is None:
            try:
                scan = register_scan(area, d1, d2, before_image="testpack/before.png", after_image="testpack/after.png")
            except ScanRegistrationError as e:
                raise click.ClickException(str(e))
        click.echo(f"Scan {scan.id} registered, running the model ({app.config['MODEL_BACKEND']})...")
        n = process_scan(scan.id)
        if n is None:
            raise click.ClickException("The model run failed. Open Admin -> Scans to see the reason.")
        click.echo(f"Done: {n} changes found.")

    @app.cli.command("build-knowledge")
    def build_knowledge_cmd():
        """Index the chatbot knowledge (guide JSON + books). With GEMINI_API_KEY it also computes the search vectors."""
        from .services.chatbot.service import build_index

        info = build_index(app.config, log=click.echo)
        click.echo(f"Chatbot knowledge: {info['guide']} guide entries, {info['book']} book passages, "
                   f"{info['embedded_now']} newly embedded, {info['remaining']} still waiting, vector search {'ON' if info['has_vectors'] else 'OFF (keyword search)'}.")

    @app.cli.command("import-analysis")
    @click.argument("folder", type=click.Path(exists=True, file_okay=False))
    def import_analysis_cmd(folder):
        """Import one delivered analysis folder (summary.json, regions.geojson, before.png ...) into the store."""
        from .services.analysis_store import AnalysisStore, StoreError

        store = AnalysisStore(app.config["ANALYSES_DIR"])
        try:
            aid, created = store.import_handoff(folder)
        except StoreError as e:
            raise click.ClickException(str(e))
        problems = store.verify_analysis_files(aid)
        click.echo(f"{'Imported' if created else 'Already imported'}: {aid}")
        if problems:
            click.echo("WARNING - integrity problems: " + "; ".join(problems))

    @app.cli.command("verify-ledger")
    def verify_ledger_cmd():
        """Check the whole hash chain and every delivered file against its sealed record."""
        from .services.analysis_store import AnalysisStore

        store = AnalysisStore(app.config["ANALYSES_DIR"])
        chain = store.verify_ledger()
        click.echo(f"Ledger: {'INTACT' if chain['valid'] else 'BROKEN at record %s (%s)' % (chain['broken_at'], chain['reason'])} "
                   f"({chain['length']} records)")
        for aid in store.ids():
            problems = store.verify_analysis_files(aid)
            click.echo(f"  {aid}: {'ok' if not problems else '; '.join(problems)}")
