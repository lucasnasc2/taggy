"""
Taggy - Flask application entry point.

Registers all route blueprints and starts background services.
Uses the Application Factory pattern (create_app()) for easier testing.
"""

import atexit
import signal
from flask import Flask
from config import Config
from utils.logging_setup import setup_logging
from services.background import start_scheduler, shutdown
from services.tagging import run_tagging_task
from services.ai_task_manager import start_ai_task_cleanup

from services.cache import start_untagged_cache_updater

from routes.main import main_bp
from routes.browser import browser_bp
from routes.api_genres import api_genres_bp
from routes.api_moods import api_moods_bp
from routes.api_suggestions import api_suggestions_bp


def create_app(config_class=Config):
    """Application factory — create and configure the Flask app."""
    app = Flask(__name__)
    app.config.from_object(config_class)
    setup_logging(app)

    # ------------------------------------------------------------------
    # Register blueprints
    # ------------------------------------------------------------------
    app.register_blueprint(main_bp)
    app.register_blueprint(browser_bp)
    app.register_blueprint(api_genres_bp)
    app.register_blueprint(api_moods_bp)
    app.register_blueprint(api_suggestions_bp)

    # ------------------------------------------------------------------
    # Start background services
    # ------------------------------------------------------------------
    start_scheduler(run_tagging_task, Config.SCHEDULE_HOURS)
    start_untagged_cache_updater()
    start_ai_task_cleanup()

    atexit.register(shutdown)
    signal.signal(signal.SIGTERM, lambda signum, frame: shutdown())
    signal.signal(signal.SIGINT, lambda signum, frame: shutdown())

    return app


# ----------------------------------------------------------------------
# Module-level convenience instance (for `flask run` without a WSGI file)
# ----------------------------------------------------------------------
app = create_app()


# ----------------------------------------------------------------------
# Start the application when run directly
# ----------------------------------------------------------------------
if __name__ == "__main__":
    if Config.FLASK_ENV == "production":
        from waitress import serve

        serve(app, host="0.0.0.0", port=5000)
    else:
        app.run(host="0.0.0.0", port=5000, debug=True)
