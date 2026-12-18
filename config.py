import os


class Config:
    # AudioMuse-AI (mood data source)
    AUDIOMUSE_URL = os.getenv("AUDIOMUSE_URL", "").rstrip("/")
    AUDIOMUSE_API_TOKEN = os.getenv("AUDIOMUSE_API_TOKEN", "")
    FLASK_ENV = os.getenv("FLASK_ENV", "development")  # 'production' or 'development'
    # ------------------------------------------------------------
    # Base directories
    # ------------------------------------------------------------
    MUSIC_ROOT = "/app/music"
    DATA_DIR = "/app/data"
    LOG_DIR = "/app/data/logs"

    # ------------------------------------------------------------
    # Genre list files
    # ------------------------------------------------------------
    # Working genre list (writable, inside DATA_DIR)
    GENRE_LIST_FILE = os.getenv(
        "GENRE_LIST_FILE", os.path.join(DATA_DIR, "genre_list.txt")
    )

    # Optional seed file (read‑only, e.g., provided at build time)
    GENRE_LIST_SEED = os.getenv(
        "GENRE_LIST_SEED",
        os.path.join("/app", "genre_list.txt"),  # default location inside container
    )

    # ------------------------------------------------------------
    # Mood list files
    # ------------------------------------------------------------
    # Working mood list (writable, inside DATA_DIR)
    MOOD_LIST_FILE = os.getenv(
        "MOOD_LIST_FILE", os.path.join(DATA_DIR, "mood_list.txt")
    )

    # ------------------------------------------------------------
    # Other working files (now all inside DATA_DIR)
    # ------------------------------------------------------------

    GENRE_STATS_CACHE = os.getenv(
        "GENRE_STATS_CACHE", os.path.join(DATA_DIR, "genre_stats.json")
    )
    MOOD_STATS_CACHE = os.getenv(
        "MOOD_STATS_CACHE", os.path.join(DATA_DIR, "mood_stats.json")
    )
    UNMATCHED_TAGS_CACHE = os.getenv(
        "UNMATCHED_TAGS_CACHE", os.path.join(DATA_DIR, "unmatched_tags_cache.json")
    )
    # ------------------------------------------------------------
    # Genre normalization rules
    # ------------------------------------------------------------
    NORMALIZATION_RULES_FILE = os.getenv(
        "NORMALIZATION_RULES_FILE", os.path.join(DATA_DIR, "normalization_rules.json")
    )
    ENABLE_NORMALIZATION_AFTER_TAGGING = (
        os.getenv("ENABLE_NORMALIZATION_AFTER_TAGGING", "true").lower() == "true"
    )
    
    # ------------------------------------------------------------
    # AI suggestion generation
    # ------------------------------------------------------------
    ENABLE_AI_SUGGESTIONS_AFTER_TAGGING = (
        os.getenv("ENABLE_AI_SUGGESTIONS_AFTER_TAGGING", "true").lower() == "true"
    )
    # ------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------
    TAGGER_LOG_FILE = os.getenv("TAGGER_LOG_FILE", os.path.join(LOG_DIR, "tagger.log"))
    
    # ------------------------------------------------------------
    # Debug mode
    # ------------------------------------------------------------
    DEBUG_MODE = os.getenv("DEBUG_MODE", "true").lower() == "true"

    # ------------------------------------------------------------
    # Tagging options
    # ------------------------------------------------------------
    SCAN_MODE = os.getenv("SCAN_MODE", "lenient")  # 'strict' or 'lenient'
    MAX_GENRES = int(os.getenv("MAX_GENRES", "3"))
    MAX_ALBUMS = int(os.getenv("MAX_ALBUMS", "0"))  # 0 = unlimited
    FORCE_ALL = os.getenv("FORCE_ALL", "false").lower() == "true"
    APPLY_MANUAL = os.getenv("APPLY_MANUAL", "false").lower() == "true"
    RARE_GENRE_THRESHOLD = int(os.getenv("RARE_GENRE_THRESHOLD", "5"))

    # Scheduler interval (hours)
    SCHEDULE_HOURS = int(os.getenv("SCHEDULE_HOURS", "8"))

    # ------------------------------------------------------------
    # External APIs – NO HARDCODED SECRETS
    # ------------------------------------------------------------
    LASTFM_API_KEY = os.environ.get("LASTFM_API_KEY")
    if not LASTFM_API_KEY:
        raise ValueError("LASTFM_API_KEY environment variable is required")

    USER_AGENT = os.getenv(
        "USER_AGENT", "GenreTagger/2.0 (https://github.com/your-repo)"
    )

    # Navidrome Subsonic API
    NAVIDROME_URL = os.environ.get("NAVIDROME_URL", "http://navidrome:4533")
    NAVIDROME_USERNAME = os.environ.get("NAVIDROME_USERNAME", "admin")
    NAVIDROME_PASSWORD = os.environ.get("NAVIDROME_PASSWORD")
    if not NAVIDROME_PASSWORD:
        raise ValueError("NAVIDROME_PASSWORD environment variable is required")

    # ------------------------------------------------------------
    # AI/DeepSeek API Configuration
    # ------------------------------------------------------------
    DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY")
    DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
    DEEPSEEK_REASONER_MODEL = os.environ.get("DEEPSEEK_REASONER_MODEL", "deepseek-reasoner")
    AI_RULE_GENERATION_ENABLED = os.environ.get("AI_RULE_GENERATION_ENABLED", "true").lower() == "true"
    MAX_AI_REQUESTS_PER_DAY = int(os.environ.get("MAX_AI_REQUESTS_PER_DAY", "10"))

    # ------------------------------------------------------------
    # Mood Analysis Configuration
    # ------------------------------------------------------------
