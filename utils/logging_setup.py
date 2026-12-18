import os
import sys
import logging
from logging.handlers import RotatingFileHandler
from config import Config


# Module-level tagger_logger, initialized by setup_logging()
tagger_logger = None


def setup_logging(app):
    """Configure logging for the application.

    Sets up:
      - stdout logging via basicConfig (root logger)
      - RotatingFileHandler for tagger-specific logs
    """
    global tagger_logger

    # ------------------------------------------------------------------
    # Setup logging for app (stdout only)
    # ------------------------------------------------------------------
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    # Ensure log directory exists
    if not os.path.exists(Config.LOG_DIR):
        os.makedirs(Config.LOG_DIR, exist_ok=True)

    # ------------------------------------------------------------------
    # Setup rotating file handler for tagger logs (both scheduled and manual actions)
    # ------------------------------------------------------------------
    tagger_log_handler = RotatingFileHandler(
        Config.TAGGER_LOG_FILE,
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
        encoding="utf-8",
    )
    tagger_log_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    )
    tagger_logger = logging.getLogger("tagger")
    tagger_logger.addHandler(tagger_log_handler)
    tagger_logger.setLevel(logging.INFO)
    tagger_logger.propagate = False  # don't also send to root logger
