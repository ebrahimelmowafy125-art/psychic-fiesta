from .extensions import celery
from .services.scan_processor import process_scan


@celery.task(name="earthsignal.run_scan")
def run_scan_task(scan_id):
    with celery.flask_app.app_context():
        return process_scan(scan_id)
