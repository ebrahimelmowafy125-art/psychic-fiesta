"""Start the API for local development:  python run.py   ->  http://localhost:5000  (Swagger: /api/docs)"""
import os

from app import create_app
from app.dbinit import init_db

app = create_app()
init_db(app)

if __name__ == "__main__":
    # FLASK_NO_RELOAD=1 (set by the VS Code debug config) keeps one process so breakpoints attach
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")), debug=True,
            use_reloader=os.getenv("FLASK_NO_RELOAD") != "1")
