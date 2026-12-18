"""
Thread-safe cache manager for genre stats, mood stats, and untagged albums.

Provides:
  - Genre stats cache: get_cached_stats, save_cached_stats, refresh_genre_stats, is_cache_stale
  - Mood stats cache: get_cached_mood_stats, save_cached_mood_stats, refresh_mood_stats
  - Untagged albums cache: update_untagged_cache, start_untagged_cache_updater,
    get_untagged_cache_data, get_untagged_cache_count, get_untagged_cache_timestamp,
    trigger_untagged_cache_update
  - Background updater thread for untagged albums lives here
"""

import os
import json
import logging
import threading
import time
from datetime import datetime, timezone

from config import Config
from . import tagger
from services.background import background_executor

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# Genre stats cache
# ----------------------------------------------------------------------
_stats_updating = False
_stats_lock = threading.Lock()


def get_cached_stats():
    """Read genre stats from cache file. Returns None if missing or corrupt."""
    cache_file = Config.GENRE_STATS_CACHE
    if not os.path.exists(cache_file):
        return None
    try:
        with open(cache_file, "r") as f:
            return json.load(f)
    except Exception:
        return None


def save_cached_stats(stats):
    """Write genre stats to cache file with a cached_at timestamp."""
    cache_file = Config.GENRE_STATS_CACHE
    stats["cached_at"] = datetime.now(timezone.utc).isoformat()
    with open(cache_file, "w") as f:
        json.dump(stats, f, indent=2)


def is_cache_stale(cache_timestamp_str, max_age_hours=3):
    """Check if a cached timestamp is older than max_age_hours."""
    try:
        cache_time = datetime.fromisoformat(
            cache_timestamp_str.replace("Z", "+00:00")
        )
        age = datetime.now(timezone.utc) - cache_time
        return age.total_seconds() > (max_age_hours * 3600)
    except Exception:
        return True  # If can't parse timestamp, treat as stale


def refresh_genre_stats():
    """Scan the library and refresh the genre stats cache.

    Thread-safe: uses _stats_lock to prevent concurrent refreshes.
    """
    global _stats_updating
    with _stats_lock:
        if _stats_updating:
            logger.info("Genre stats refresh already in progress, skipping")
            return
        _stats_updating = True
    try:
        genre_set = tagger.load_genre_list(
            Config.GENRE_LIST_FILE, Config.GENRE_LIST_SEED
        )
        stats = tagger.scan_genre_stats(
            Config.MUSIC_ROOT, genre_set, Config.RARE_GENRE_THRESHOLD
        )
        save_cached_stats(stats)
        return stats
    finally:
        with _stats_lock:
            _stats_updating = False


# ----------------------------------------------------------------------
# Mood stats cache
# ----------------------------------------------------------------------
_mood_stats_updating = False
_mood_stats_lock = threading.Lock()


def get_cached_mood_stats():
    """Read mood stats from cache file. Returns None if missing or corrupt."""
    cache_file = Config.MOOD_STATS_CACHE
    if not os.path.exists(cache_file):
        return None
    try:
        with open(cache_file, "r") as f:
            return json.load(f)
    except Exception:
        return None


def save_cached_mood_stats(stats):
    """Write mood stats to cache file with a cached_at timestamp."""
    cache_file = Config.MOOD_STATS_CACHE
    stats["cached_at"] = datetime.now(timezone.utc).isoformat()
    with open(cache_file, "w") as f:
        json.dump(stats, f, indent=2)


def refresh_mood_stats():
    """Scan the library and refresh the mood stats cache.

    Thread-safe: uses _mood_stats_lock to prevent concurrent refreshes.
    """
    global _mood_stats_updating
    with _mood_stats_lock:
        if _mood_stats_updating:
            logger.info("Mood stats refresh already in progress, skipping")
            return
        _mood_stats_updating = True
    try:
        mood_set = _load_mood_list_file()
        stats = tagger.scan_mood_stats(
            Config.MUSIC_ROOT, mood_set, Config.RARE_GENRE_THRESHOLD
        )
        save_cached_mood_stats(stats)
        return stats
    finally:
        with _mood_stats_lock:
            _mood_stats_updating = False


# ----------------------------------------------------------------------
# Mood list file I/O (needed internally by refresh_mood_stats)
# ----------------------------------------------------------------------
def _load_mood_list_file():
    """Load the mood master list from file."""
    if not os.path.exists(Config.MOOD_LIST_FILE):
        return []
    with open(Config.MOOD_LIST_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


# ----------------------------------------------------------------------
# Untagged albums cache
# ----------------------------------------------------------------------
_untagged_cache_lock = threading.Lock()
_untagged_cache = {
    "data": [],
    "timestamp": None,
    "updating": False,
}
_UNTAGGED_CACHE_TTL = 1800  # 30 minutes


def scan_untagged_albums_full():
    """Walk MUSIC_ROOT and return a list of untagged album dicts."""
    result = []
    for artist_name in sorted(os.listdir(Config.MUSIC_ROOT)):
        artist_path = os.path.join(Config.MUSIC_ROOT, artist_name)
        if not os.path.isdir(artist_path) or artist_name.startswith("_"):
            continue
        for album_folder in sorted(os.listdir(artist_path)):
            album_path = os.path.join(artist_path, album_folder)
            if not os.path.isdir(album_path):
                continue
            if not tagger.is_album_folder(album_path):
                continue
            if not tagger.check_album(album_path, "lenient"):
                continue

            first_track = None
            for fname in sorted(os.listdir(album_path)):
                if os.path.splitext(fname)[1].lower() in tagger.HANDLERS:
                    first_track = fname
                    break
            result.append(
                {
                    "artist": artist_name,
                    "album_folder": album_folder,
                    "first_track": first_track,
                }
            )
    return result


def update_untagged_cache():
    """Refresh the untagged albums cache in a thread-safe manner."""
    global _untagged_cache
    with _untagged_cache_lock:
        if _untagged_cache["updating"]:
            return
        _untagged_cache["updating"] = True

    try:
        data = scan_untagged_albums_full()
        with _untagged_cache_lock:
            _untagged_cache = {
                "data": data,
                "timestamp": datetime.now(timezone.utc),
                "updating": False,
            }
        logger.info(f"Untagged cache updated with {len(data)} albums.")
    except Exception as e:
        logger.error(f"Failed to update untagged cache: {e}")
        with _untagged_cache_lock:
            _untagged_cache["updating"] = False


def start_untagged_cache_updater():
    """Start a daemon thread that periodically refreshes the untagged cache."""
    def updater_loop():
        while True:
            time.sleep(_UNTAGGED_CACHE_TTL)
            update_untagged_cache()

    thread = threading.Thread(target=updater_loop, daemon=True)
    thread.start()
    logger.info("Untagged cache background updater started")


def get_untagged_cache_data():
    """Thread-safe getter for untagged cache data."""
    with _untagged_cache_lock:
        return _untagged_cache["data"]


def get_untagged_cache_count():
    """Thread-safe getter for untagged cache count."""
    with _untagged_cache_lock:
        return len(_untagged_cache["data"])


def get_untagged_cache_timestamp():
    """Thread-safe getter for untagged cache timestamp."""
    with _untagged_cache_lock:
        return _untagged_cache["timestamp"]


def trigger_untagged_cache_update():
    """Submit an async refresh of the untagged cache via the background executor."""
    background_executor.submit(update_untagged_cache)
