"""Celery entrypoint:  celery -A app.worker:celery worker -l info"""
from . import create_app
from .extensions import celery

flask_app = create_app()

from . import tasks  # noqa: E402,F401  (registers tasks)
