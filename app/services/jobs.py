"""How a scan job is executed, chosen by JOBS_BACKEND:

* thread  (default) - background thread inside the API process. Zero setup.
* inline            - synchronous (used by the tests).
* celery            - Celery worker + Redis (`celery -A app.worker:celery worker`).
"""
import threading

from flask import current_app

from .scan_processor import process_scan


def enqueue_scan(scan_id) -> str:
    mode = current_app.config["JOBS_BACKEND"]
    if mode == "celery":
        from ..tasks import run_scan_task

        return str(run_scan_task.delay(scan_id).id)
    if mode == "inline":
        process_scan(scan_id)
        return "inline"
    app = current_app._get_current_object()

    def _job():
        with app.app_context():
            process_scan(scan_id)

    threading.Thread(target=_job, name=f"scan-{scan_id}", daemon=True).start()
    return f"thread-{scan_id}"
