"""Central configuration. Everything is overridable through environment variables / backend/.env"""
import os
import tempfile
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../backend
load_dotenv(os.path.join(BASE_DIR, ".env"))  # must run before geo_types reads DATABASE_URL


def _bool(name, default="false"):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class Config:
    # --- Core ---
    # Default: a SQLite file next to the code. For PostgreSQL/PostGIS set e.g.
    # DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/earthsignal
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "earthsignal.db").replace("\\", "/")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    JSON_SORT_KEYS = False
    PROPAGATE_EXCEPTIONS = False

    # --- Auth ---
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "dev-secret-change-me-please-32-bytes-min")
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(minutes=int(os.getenv("JWT_ACCESS_MINUTES", "30")))
    JWT_REFRESH_TOKEN_EXPIRES = timedelta(days=int(os.getenv("JWT_REFRESH_DAYS", "7")))

    # --- CORS ---
    CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]

    # --- OpenAPI / Swagger (served at /api/docs, spec at /api/openapi.json) ---
    API_TITLE = "EarthSignal API"
    API_VERSION = "v1"
    OPENAPI_VERSION = "3.0.3"
    OPENAPI_URL_PREFIX = "/api"
    OPENAPI_JSON_PATH = "openapi.json"
    OPENAPI_SWAGGER_UI_PATH = "/docs"
    OPENAPI_SWAGGER_UI_URL = "https://cdn.jsdelivr.net/npm/swagger-ui-dist/"
    API_SPEC_OPTIONS = {
        "info": {
            "description": (
                "Satellite change-detection platform for the Nile Delta. Detects changes that already "
                "happened between two Sentinel-2 acquisitions (it does not predict the future). "
                "Low-confidence detections go to a human review queue.\n\n"
                "Errors share one shape: `{code, status, message?, errors?}`."
            )
        },
        "components": {
            "securitySchemes": {
                "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
            }
        },
        "security": [{"bearerAuth": []}],
    }

    # --- Jobs ---
    JOBS_BACKEND = os.getenv("JOBS_BACKEND", "thread")  # thread | inline | celery
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")  # only for JOBS_BACKEND=celery
    CELERY_TASK_ALWAYS_EAGER = False

    # --- Model integration (see docs/MODEL_CONTRACT.md) ---
    MODEL_BACKEND = os.getenv("MODEL_BACKEND", "mock")  # mock | http
    MODEL_URL = os.getenv("MODEL_URL", "http://localhost:8000")
    MODEL_TIMEOUT_SECONDS = int(os.getenv("MODEL_TIMEOUT_SECONDS", "300"))
    MODEL_SEND_IMAGES = _bool("MODEL_SEND_IMAGES", "true")  # embed PNG previews as base64
    MOCK_MODEL_DELAY_SECONDS = float(os.getenv("MOCK_MODEL_DELAY_SECONDS", "1.5"))

    # --- Confidence / alert thresholds (defaults; admin can override in DB) ---
    REVIEW_THRESHOLD = float(os.getenv("REVIEW_THRESHOLD", "0.5"))
    MIN_CONFIDENCE = float(os.getenv("MIN_CONFIDENCE", "0.05"))

    # --- help chatbot (RAG over knowledge/ + Gemini). No key = it still works in "guide only" mode. ---
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    GEMINI_FALLBACK_MODELS = os.getenv("GEMINI_FALLBACK_MODELS", "gemini-flash-latest,gemini-3.1-flash-lite")  # tried if the model above is not found
    GEMINI_EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
    GEMINI_THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "")  # optional: minimal | low | medium | high
    CHATBOT_TOP_K = int(os.getenv("CHATBOT_TOP_K", "6"))
    CHATBOT_EMBED_BATCH = int(os.getenv("CHATBOT_EMBED_BATCH", "20"))   # passages per request (free tier: ~100 per minute)
    CHATBOT_EMBED_PACE = float(os.getenv("CHATBOT_EMBED_PACE", "13"))   # seconds to wait between batches
    CHATBOT_RATE_PER_MIN = int(os.getenv("CHATBOT_RATE_PER_MIN", "15"))
    CHATBOT_SITE_DIR = os.getenv("CHATBOT_SITE_DIR", os.path.join(BASE_DIR, "knowledge", "site"))
    CHATBOT_BOOKS_DIR = os.getenv("CHATBOT_BOOKS_DIR", os.path.join(BASE_DIR, "knowledge", "books"))
    CHATBOT_CACHE = os.getenv("CHATBOT_CACHE", os.path.join(BASE_DIR, "knowledge", ".cache", "embeddings.npz"))

    # --- Imagery ---
    IMAGE_STORAGE_DIR = os.getenv("IMAGE_STORAGE_DIR", os.path.join(BASE_DIR, "storage", "images"))
    # planetary   = real Sentinel-2 L2A scenes from Microsoft Planetary Computer (free, no key, needs internet)
    # placeholder = offline synthetic imagery (demo / tests)
    IMAGERY_PROVIDER = os.getenv("IMAGERY_PROVIDER", "planetary")
    IMAGERY_MAX_CLOUD = float(os.getenv("IMAGERY_MAX_CLOUD", "30"))      # default max cloud cover (%)
    IMAGERY_WINDOW_DAYS = int(os.getenv("IMAGERY_WINDOW_DAYS", "7"))     # +/- days when snapping a date to a scene

    # --- Regions the user may draw ---
    MIN_AOI_KM2 = float(os.getenv("MIN_AOI_KM2", "0.25"))
    MAX_AOI_KM2 = float(os.getenv("MAX_AOI_KM2", "400"))                 # ~20 x 20 km, fits one preview at ~13 m/px
    DOMAIN_MIN_OVERLAP = float(os.getenv("DOMAIN_MIN_OVERLAP", "0.8"))   # share of a drawn region that must lie inside the Delta

    # --- Analyses (AI track results: before/after, regions, review, ledger) ---
    ANALYSES_DIR = os.getenv("ANALYSES_DIR", os.path.join(BASE_DIR, "storage", "analyses"))
    PACKAGED_ANALYSES_DIR = os.getenv("PACKAGED_ANALYSES_DIR", os.path.join(BASE_DIR, "demo_data", "handoffs"))
    ANALYSES_AUTO_IMPORT = _bool("ANALYSES_AUTO_IMPORT", "true")   # copy the delivered real results in on first start
    # empty = packaged mode (opens the delivered real results). e.g. http://localhost:8001 = live AI service (/ai)
    AI_SERVICE_URL = os.getenv("AI_SERVICE_URL", "").strip()
    AI_SERVICE_TIMEOUT = int(os.getenv("AI_SERVICE_TIMEOUT", "900"))
    AI_SERVICE_POLL_SECONDS = float(os.getenv("AI_SERVICE_POLL_SECONDS", "3"))

    # --- Seed ---
    SEED_ON_START = _bool("SEED_ON_START", "true")   # create admin + Nile Delta zone when the DB is empty
    SEED_DEMO = _bool("SEED_DEMO", "false")          # also create fake demo users/scans/changes
    SEED_ADMIN_EMAIL = os.getenv("SEED_ADMIN_EMAIL", "admin@earthsignal.local")
    SEED_ADMIN_PASSWORD = os.getenv("SEED_ADMIN_PASSWORD", "Admin123!")
    SEED_USER_PASSWORD = os.getenv("SEED_USER_PASSWORD", "User123!")
    ALLOW_REGISTRATION = _bool("ALLOW_REGISTRATION", "true")          # public "Create account"
    REGISTER_RATE_PER_HOUR = int(os.getenv("REGISTER_RATE_PER_HOUR", "10"))  # sign-ups per IP address per hour


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(tempfile.gettempdir(), "earthsignal_test.db").replace("\\", "/")
    JOBS_BACKEND = "inline"
    SEED_ON_START = False
    SEED_DEMO = False
    REGISTER_RATE_PER_HOUR = 1000
    MODEL_BACKEND = "mock"
    MOCK_MODEL_DELAY_SECONDS = 0
    IMAGERY_PROVIDER = "placeholder"
    IMAGE_STORAGE_DIR = os.path.join(tempfile.gettempdir(), "earthsignal-test-images")
    ANALYSES_DIR = os.path.join(tempfile.gettempdir(), "earthsignal-test-analyses")
    ANALYSES_AUTO_IMPORT = False
    JWT_SECRET_KEY = "test-secret-key-that-is-long-enough-123456"
