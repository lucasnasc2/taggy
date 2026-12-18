"""
Background tagging tasks and related state management.

Provides:
  - run_tagging_task(): main scheduled tagging routine
  - run_normalization_task(): genre normalization in library
  - run_ai_suggestion_task(): AI suggestion generation for untagged albums
  - Query functions for global state (get_tagging_status, etc.)
  - File I/O helpers for genre/mood/normalization lists
  - AI task management helpers
"""

import os
import sys
import json
import logging
import threading
import time
from datetime import datetime, timezone

from config import Config
from . import tagger
from . import ai_suggestion_engine
from . import ai_mood_analysis
from . import ai_genre_normalizer
from services.background import background_executor
from services.cache import (
    refresh_genre_stats,
    refresh_mood_stats,
    get_untagged_cache_data,
    get_untagged_cache_count,
    get_untagged_cache_timestamp,
    trigger_untagged_cache_update,
    update_untagged_cache,
    start_untagged_cache_updater,
    get_cached_stats,
    get_cached_mood_stats,
    is_cache_stale,
)
from services.ai_task_manager import (
    create_ai_task,
    update_ai_task,
    get_ai_task,
    start_ai_task_cleanup,
)

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# Global state for background jobs
# ----------------------------------------------------------------------

last_run = None
last_run_status = "Not started"
job_running = False
schedule_enabled = True
_schedule_lock = threading.Lock()
_state_lock = threading.Lock()


# ----------------------------------------------------------------------
# Main tagging routine (called by scheduler)
# ----------------------------------------------------------------------

def run_tagging_task():
    from utils.logging_setup import tagger_logger

    global last_run, last_run_status, job_running
    with _state_lock:
        if job_running:
            logger.info("Tagging job already running, skipping.")
            return
        job_running = True
        last_run_status = "Running"
    try:
        logger.info("Starting scheduled tagging task")

        tagger_logger.info("=" * 60)
        tagger_logger.info(f"Tagging task started at {datetime.now(timezone.utc)}")
        tagger_logger.info("=" * 60)

        genre_set = tagger.load_genre_list(
            Config.GENRE_LIST_FILE, Config.GENRE_LIST_SEED
        )

        all_albums, to_process = tagger.scan_library(
            Config.MUSIC_ROOT, Config.SCAN_MODE
        )
        if Config.FORCE_ALL:
            albums_to_process = all_albums
            tagger_logger.info(
                f"FORCE_ALL enabled, processing all {len(albums_to_process)} albums"
            )
        else:
            albums_to_process = to_process
            tagger_logger.info(f"Found {len(albums_to_process)} albums needing tagging")

        tagged_count = 0
        skipped_count = 0
        album_count = 0
        unmatched_tags = set()

        for artist, album_folder, cleaned_album in albums_to_process:
            album_path = os.path.join(Config.MUSIC_ROOT, artist, album_folder)
            album_count += 1
            if Config.MAX_ALBUMS and album_count > Config.MAX_ALBUMS:
                tagger_logger.info(
                    f"Reached max albums limit {Config.MAX_ALBUMS}, stopping"
                )
                break

            tagger_logger.info(f"[{album_count}] {artist} - {album_folder}")
            allow_artist = artist != "Various Artists"
            tags = tagger.fetch_all_tags(
                artist,
                cleaned_album,
                Config.LASTFM_API_KEY,
                Config.USER_AGENT,
                allow_artist,
            )

            if not tags:
                skipped_count += 1
                continue

            for t in tags:
                name = t.get("name", "").strip()
                if name and name.lower() not in genre_set:
                    unmatched_tags.add(name.lower())

            matching = tagger.get_matching_genres(tags, genre_set)
            if not matching:
                skipped_count += 1
                continue

            tagger.write_genre_to_files(album_path, matching, Config.MAX_GENRES)
            tagged_count += 1

        if unmatched_tags:
            cache_data = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "unmatched": sorted(list(unmatched_tags)),
            }
            os.makedirs(os.path.dirname(Config.UNMATCHED_TAGS_CACHE), exist_ok=True)
            with open(Config.UNMATCHED_TAGS_CACHE, "w", encoding="utf-8") as f:
                json.dump(cache_data, f)
            tagger_logger.info(
                f"Unmatched tags cache saved with {len(unmatched_tags)} items."
            )

        tagger_logger.info(
            f"Tagging complete. Processed {album_count} albums, tagged {tagged_count}, skipped {skipped_count}"
        )
        with _state_lock:
            last_run_status = "Success"

        # Refresh stats in background
        background_executor.submit(refresh_genre_stats)

        # Run post-tagging chain sequentially in a single background thread
        if Config.ENABLE_NORMALIZATION_AFTER_TAGGING:
            tagger_logger.info("Triggering post-tagging chain (normalization → suggestions → sonic → mood)...")
            background_executor.submit(_run_post_tagging_chain)

    except Exception as e:
        tagger_logger.error(f"Error during tagging task: {e}")
        import traceback

        traceback.print_exc(file=sys.stderr)
        with _state_lock:
            last_run_status = f"Error: {str(e)}"
    finally:
        with _state_lock:
            last_run = datetime.now(timezone.utc)
            job_running = False
        logger.info("Tagging task finished")


# ----------------------------------------------------------------------
# File I/O helpers
# ----------------------------------------------------------------------
def read_genre_list_file():
    if not os.path.exists(Config.GENRE_LIST_FILE):
        return []
    with open(Config.GENRE_LIST_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def write_genre_list_file(genres):
    with open(Config.GENRE_LIST_FILE, "w", encoding="utf-8") as f:
        for g in sorted(genres):
            f.write(g + "\n")


def update_genre_list_file(old_genre, new_genre):
    genres = read_genre_list_file()
    old_lower = old_genre.lower()
    updated = []
    for g in genres:
        if g.lower() == old_lower:
            updated.append(new_genre)
        else:
            updated.append(g)
    write_genre_list_file(updated)


def remove_from_genre_list_file(genre):
    genres = read_genre_list_file()
    genre_lower = genre.lower()
    updated = [g for g in genres if g.lower() != genre_lower]
    write_genre_list_file(updated)


def load_mood_list_file():
    if not os.path.exists(Config.MOOD_LIST_FILE):
        return []
    with open(Config.MOOD_LIST_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def write_mood_list_file(moods):
    with open(Config.MOOD_LIST_FILE, "w", encoding="utf-8") as f:
        for m in sorted(moods):
            f.write(m + "\n")



def load_normalization_rules():
    """Load normalization rules from file."""
    rules_file = Config.NORMALIZATION_RULES_FILE
    if not os.path.exists(rules_file):
        return []
    try:
        with open(rules_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("rules", [])
    except Exception as e:
        logger.error(f"Error loading normalization rules: {e}")
        return []


def save_normalization_rules(rules):
    """Save normalization rules to file."""
    rules_file = Config.NORMALIZATION_RULES_FILE
    try:
        data = {"rules": rules}
        with open(rules_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        logger.info(f"Saved {len(rules)} normalization rules to {rules_file}")
    except Exception as e:
        logger.error(f"Error saving normalization rules: {e}")
        raise


# ----------------------------------------------------------------------
# Post-tagging chain — runs tasks sequentially in a single background thread
# ----------------------------------------------------------------------

def _run_post_tagging_chain():
    """Run post-tagging tasks sequentially: normalization → suggestions → sonic → mood.

    Called as a single background_executor.submit() from run_tagging_task() so that
    each step completes before the next begins, rather than all running concurrently.
    """
    from utils.logging_setup import tagger_logger

    # Step 1: Genre normalization
    tagger_logger.info("Starting post-tagging chain: genre normalization...")
    run_normalization_task()

    # Step 2: AI suggestion generation (after normalization)
    if Config.ENABLE_AI_SUGGESTIONS_AFTER_TAGGING:
        tagger_logger.info("Post-tagging chain: AI suggestion generation...")
        run_ai_suggestion_task()
    else:
        tagger_logger.info("Post-tagging chain: AI suggestions disabled, skipping.")

    # Step 3: Sonic feature preprocessing (after suggestions)
    tagger_logger.info("Post-tagging chain: sonic feature preprocessing...")
    ai_mood_analysis.preprocess_sonic_features()

    # Step 4: Mood auto-tagging (after sonic preprocessing)
    tagger_logger.info("Post-tagging chain: mood auto-tagging...")
    run_mood_tagging_task()

    tagger_logger.info("Post-tagging chain complete.")


# ----------------------------------------------------------------------
# Normalization task

# ----------------------------------------------------------------------
def run_normalization_task():
    """Background task to normalize all genres using current rules."""
    from utils.logging_setup import tagger_logger

    tagger_logger.info("=" * 60)
    tagger_logger.info("Starting genre normalization task")
    start_time = datetime.now(timezone.utc)
    try:
        variant_map = tagger.load_normalization_rules(Config.NORMALIZATION_RULES_FILE)
        if not variant_map:
            tagger_logger.info("No normalization rules defined. Skipping.")
            return
        files_updated, total_processed, errors = tagger.normalize_genres_in_library(
            Config.MUSIC_ROOT, variant_map
        )
        elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
        tagger_logger.info(
            f"Normalization complete: {files_updated} files updated, "
            f"{total_processed} files processed, {len(errors)} errors in {elapsed:.2f}s"
        )
        if errors:
            tagger_logger.warning(f"First 10 errors: {errors[:10]}")
        # Refresh genre stats after normalization
        background_executor.submit(refresh_genre_stats)
    except Exception as e:
        tagger_logger.error(f"Normalization failed: {e}")
        import traceback

        traceback.print_exc(file=sys.stderr)


# ----------------------------------------------------------------------
# AI suggestion task
# ----------------------------------------------------------------------
def run_ai_suggestion_task():
    """Background task to generate AI suggestions for untagged albums."""
    from utils.logging_setup import tagger_logger

    tagger_logger.info("=" * 60)
    tagger_logger.info("Starting AI suggestion generation task")
    start_time = datetime.now(timezone.utc)

    try:
        # Get AI suggestion engine
        suggestion_engine = ai_suggestion_engine.get_ai_suggestion_engine()

        if not suggestion_engine.ai_tools.is_available():
            tagger_logger.warning("AI service not available. Skipping suggestion generation.")
            return

        # Get untagged albums from cache
        untagged_albums = get_untagged_cache_data()


        if not untagged_albums:
            tagger_logger.info("No untagged albums found. Skipping suggestion generation.")
            return

        tagger_logger.info(f"Found {len(untagged_albums)} untagged albums for AI suggestions")

        # Process albums in batches
        result = suggestion_engine.batch_generate_for_albums(
            albums=untagged_albums,
            max_per_batch=5  # Small batches to respect API limits
        )

        elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()

        if result["success"]:
            tagger_logger.info(
                f"AI suggestion generation complete: {result['processed']} albums processed, "
                f"{result['generated']} new suggestions generated in {elapsed:.2f}s"
            )
        else:
            tagger_logger.error(f"AI suggestion generation failed: {result.get('error', 'Unknown error')}")

    except Exception as e:
        tagger_logger.error(f"AI suggestion task failed: {e}")
        import traceback
        traceback.print_exc(file=sys.stderr)


# ----------------------------------------------------------------------
# Mood auto-tagging task
# ----------------------------------------------------------------------
def run_mood_tagging_task():
    """
    Background task to auto-tag tracks with AI-generated mood tags.

    Walks the music library, loads existing .json sonic cache files (created by
    preprocess_sonic_features), runs AI mood analysis on the cached features,
    and writes the resulting mood descriptors directly to each track's mood tag.

    Skips tracks that already have a mood tag so admin manual fixes are not
    overwritten on subsequent runs.
    """
    from pathlib import Path
    from utils.logging_setup import tagger_logger

    tagger_logger.info("=" * 60)
    tagger_logger.info("Starting mood auto-tagging task")
    start_time = datetime.now(timezone.utc)

    music_root = Path(Config.MUSIC_ROOT)
    processed_count = 0
    skipped_no_cache = 0
    skipped_has_mood = 0
    tagged_count = 0
    error_count = 0

    try:
        # Check if AI service is available
        from .ai_tools import get_ai_tools
        ai_tools = get_ai_tools()
        if not ai_tools.is_available():
            tagger_logger.warning("[MOOD] AI service not available. Skipping mood auto-tagging.")
            return

        tagger_logger.info("[MOOD] Scanning library for tracks to mood-tag...")

        for audio_path in music_root.rglob("*"):
            if not audio_path.is_file():
                continue
            ext = audio_path.suffix.lower()
            if ext not in ai_mood_analysis.AUDIO_EXTENSIONS:
                continue

            relative = audio_path.relative_to(music_root)
            json_path = audio_path.with_suffix(".json")

            # Skip if no sonic cache exists (preprocess_sonic_features hasn't run for this file)
            if not json_path.exists():
                skipped_no_cache += 1
                continue

            # Skip if track already has a mood tag (preserve manual edits)
            try:
                tags = tagger.get_file_tags(str(audio_path))
                if tags and tags.get("mood", "").strip():
                    skipped_has_mood += 1
                    continue
            except Exception:
                pass  # If we can't read tags, try to process anyway

            processed_count += 1
            tagger_logger.info(f"[MOOD] Processing {relative}")

            try:
                # Load cached sonic features
                with open(json_path, "r", encoding="utf-8") as f:
                    cache_data = json.load(f)

                features = cache_data.get("filtered_features")
                lyrics_sample = cache_data.get("lyrics_sample", "")

                if not features:
                    tagger_logger.warning(f"[MOOD] No filtered features in cache for {relative}")
                    error_count += 1
                    continue

                # Run AI mood analysis
                moods = ai_mood_analysis.analyze_mood_with_ai(features, lyrics_sample)

                if not moods:
                    tagger_logger.warning(f"[MOOD] No moods returned for {relative}")
                    error_count += 1
                    continue

                # Write mood tag to file
                mood_string = ",".join(moods)
                success = tagger.set_file_tags(str(audio_path), {"mood": mood_string})

                if success:
                    tagger_logger.info(f"[MOOD] Tagged {relative} → {mood_string}")
                    tagged_count += 1
                else:
                    tagger_logger.error(f"[MOOD] Failed to write mood tag for {relative}")
                    error_count += 1

            except Exception as e:
                tagger_logger.error(f"[MOOD] Error processing {relative}: {e}")
                error_count += 1

        elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
        tagger_logger.info(
            f"[MOOD] Auto-tagging complete: {tagged_count} tagged, "
            f"{processed_count} processed, {skipped_no_cache} no cache, "
            f"{skipped_has_mood} already have mood, "
            f"{error_count} errors in {elapsed:.2f}s"
        )

        # Refresh mood stats after tagging
        background_executor.submit(refresh_mood_stats)

    except Exception as e:
        tagger_logger.error(f"[MOOD] Mood auto-tagging task failed: {e}")
        import traceback
        traceback.print_exc(file=sys.stderr)


# ----------------------------------------------------------------------
# Scheduler helpers

# ----------------------------------------------------------------------
def get_next_run_time():

    from services.background import get_scheduler
    with _schedule_lock:
        if not schedule_enabled:
            return None
    sched = get_scheduler()
    if sched is None:
        return None
    job = sched.get_job("tagging_job")
    return job.next_run_time if job else None


# ----------------------------------------------------------------------
# Public query interface
# ----------------------------------------------------------------------
def get_tagging_status():
    """Return a dict with current tagging job state."""
    with _state_lock:
        last_run_copy = last_run
        last_run_status_copy = last_run_status
        job_running_copy = job_running
    with _schedule_lock:
        schedule_enabled_copy = schedule_enabled
    untagged_count = get_untagged_cache_count()
    next_run = get_next_run_time()
    return {
        "last_run": last_run_copy.isoformat() if last_run_copy else None,
        "status": last_run_status_copy,
        "job_running": job_running_copy,
        "untagged_albums": untagged_count,
        "schedule_enabled": schedule_enabled_copy,
        "next_run": next_run.isoformat() if next_run else None,
    }


def get_schedule_state():

    with _schedule_lock:
        return schedule_enabled, get_next_run_time()


def toggle_schedule(enable):
    from services.background import get_scheduler
    global schedule_enabled
    with _schedule_lock:
        sched = get_scheduler()
        if sched is None:
            return False
        if enable and not schedule_enabled:
            sched.resume_job("tagging_job")
            schedule_enabled = True
        elif not enable and schedule_enabled:
            sched.pause_job("tagging_job")
            schedule_enabled = False
    return True
