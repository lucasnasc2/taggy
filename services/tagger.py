#!/usr/bin/env python3
"""
Core genre tagging logic extracted from the original script.
"""

import os
import re
import time
import requests
import logging
import json
import threading
import shutil
from mutagen import File
from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC
from mutagen.oggopus import OggOpus
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis

HANDLERS = {
    ".mp3": EasyID3,
    ".flac": FLAC,
    ".opus": OggOpus,
    ".ogg": OggVorbis,
    ".m4a": MP4,
    ".m4b": MP4,
    ".mp4": MP4,
}

LASTFM_API_URL = "http://ws.audioscrobbler.com/2.0/"
MB_API_URL = "https://musicbrainz.org/ws/2/"

_rate_lock = threading.Lock()
_last_request_time = 0
REQUEST_INTERVAL = 1.0

logger = logging.getLogger("tagger")


def rate_limit():
    global _last_request_time
    with _rate_lock:
        now = time.time()
        elapsed = now - _last_request_time
        if elapsed < REQUEST_INTERVAL:
            time.sleep(REQUEST_INTERVAL - elapsed)
        _last_request_time = time.time()


def normalize_genre_string(genre_str):
    if not genre_str:
        return ""
    parts = [p.strip() for p in genre_str.split(",") if p.strip()]
    return ",".join(parts)


def load_genre_list(filepath, seed_path=None):
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    if not os.path.exists(filepath):
        if seed_path and os.path.exists(seed_path):
            import shutil

            shutil.copy(seed_path, filepath)
        else:
            open(filepath, "a").close()
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return {line.strip().lower() for line in f if line.strip()}
    except FileNotFoundError:
        return set()


def clean_album_name(folder_name):
    match = re.match(r"^\d{4}\s+-\s+(.*)", folder_name)
    return match.group(1).strip() if match else folder_name


def is_album_folder(path):
    try:
        for entry in os.listdir(path):
            full = os.path.join(path, entry)
            if os.path.isfile(full) and os.path.splitext(entry)[1].lower() in HANDLERS:
                return True
    except OSError:
        pass
    return False


def extract_artist_album_from_path(path):
    album_folder = os.path.basename(path)
    artist_folder = os.path.basename(os.path.dirname(path))
    cleaned_album = clean_album_name(album_folder)
    return artist_folder, cleaned_album


# ----------------------------------------------------------------------
# MusicBrainz helpers
# ----------------------------------------------------------------------
def mb_request(endpoint, params=None, user_agent=None):
    rate_limit()
    url = MB_API_URL + endpoint
    headers = {"User-Agent": user_agent or "GenreTagger/2.0"}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logger.error(f"    ⚠ MusicBrainz request failed: {e}")
        return None


def musicbrainz_search_release(artist, album, user_agent):
    query = f'artist:"{artist}" AND release:"{album}"'
    params = {"query": query, "fmt": "json"}
    data = mb_request("release/", params, user_agent)
    if not data:
        return None
    releases = data.get("releases", [])
    if not releases:
        return None
    releases.sort(key=lambda x: int(x.get("score", 0)), reverse=True)
    return releases[0]["id"]


def musicbrainz_fetch_release_tags(release_mbid, user_agent):
    params = {"fmt": "json", "inc": "tags"}
    data = mb_request(f"release/{release_mbid}", params, user_agent)
    if not data:
        return []
    return data.get("tags", [])


def musicbrainz_search_artist(artist_name, user_agent):
    params = {"query": f'artist:"{artist_name}"', "fmt": "json"}
    data = mb_request("artist/", params, user_agent)
    if not data:
        return None
    artists = data.get("artists", [])
    if not artists:
        return None
    artists.sort(key=lambda x: int(x.get("score", 0)), reverse=True)
    return artists[0]["id"]


def musicbrainz_fetch_artist_tags(artist_mbid, user_agent):
    params = {"fmt": "json", "inc": "tags"}
    data = mb_request(f"artist/{artist_mbid}", params, user_agent)
    if not data:
        return []
    return data.get("tags", [])


# ----------------------------------------------------------------------
# Last.fm helpers
# ----------------------------------------------------------------------
def lastfm_request(params, api_key):
    rate_limit()
    params["api_key"] = api_key
    params["format"] = "json"
    try:
        resp = requests.get(LASTFM_API_URL, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            logger.error(f"    ⚠ Last.fm API error: {data['message']}")
            return None
        return data
    except Exception as e:
        logger.warning(f"    ⚠ Last.fm request failed: {e}")
        return None


def fetch_lastfm_album_tags(artist, album, api_key):
    params = {
        "method": "album.getTopTags",
        "artist": artist,
        "album": album,
        "autocorrect": 1,
    }
    data = lastfm_request(params, api_key)
    if not data:
        return []
    return data.get("toptags", {}).get("tag", [])


def fetch_lastfm_artist_tags(artist, api_key):
    params = {"method": "artist.getTopTags", "artist": artist, "autocorrect": 1}
    data = lastfm_request(params, api_key)
    if not data:
        return []
    return data.get("toptags", {}).get("tag", [])


# ----------------------------------------------------------------------
# Genre matching and writing
# ----------------------------------------------------------------------
def get_matching_genres(tags, genre_set):
    return [
        tag.get("name", "").strip().lower()
        for tag in tags
        if tag.get("name", "").strip().lower() in genre_set
    ]


def write_genre_to_files(album_path, genres, max_genres=3):
    if not genres:
        return
    genres_to_write = [g.lower() for g in genres[:max_genres]]
    genre_string = ",".join(genres_to_write)

    for filename in os.listdir(album_path):
        filepath = os.path.join(album_path, filename)
        if not os.path.isfile(filepath):
            continue
        ext = os.path.splitext(filename)[1].lower()
        if ext not in HANDLERS:
            continue

        try:
            audio = File(filepath, easy=True)
            if audio is None:
                handler = HANDLERS.get(ext)
                if handler:
                    audio = handler(filepath)
                else:
                    continue

            if isinstance(audio, MP4):
                audio["\xa9gen"] = [genre_string]
            else:
                audio["genre"] = genre_string

            audio.save()
            logger.info(f"      ✓ {filename} → {genre_string}")
        except Exception as e:
            logger.error(f"      ✗ {filename}: {e}")


def fetch_all_tags(artist, album, api_key, user_agent, allow_artist=True):
    release_mbid = musicbrainz_search_release(artist, album, user_agent)
    if release_mbid:
        tags = musicbrainz_fetch_release_tags(release_mbid, user_agent)
        if tags:
            logger.info(f"    📀 Found {len(tags)} release tag(s) from MusicBrainz.")
            tags.sort(key=lambda x: x.get("count", 0), reverse=True)
            return tags

    if allow_artist:
        artist_mbid = musicbrainz_search_artist(artist, user_agent)
        if artist_mbid:
            tags = musicbrainz_fetch_artist_tags(artist_mbid, user_agent)
            if tags:
                logger.info(
                    f"    🧑‍🎤 Found {len(tags)} artist tag(s) from MusicBrainz."
                )
                tags.sort(key=lambda x: x.get("count", 0), reverse=True)
                return tags

    tags = fetch_lastfm_album_tags(artist, album, api_key)
    if tags:
        logger.info(f"    📀 Found {len(tags)} album tag(s) from Last.fm.")
        return tags

    if allow_artist:
        tags = fetch_lastfm_artist_tags(artist, api_key)
        if tags:
            logger.info(f"    🧑‍🎤 Found {len(tags)} artist tag(s) from Last.fm.")
            return tags

    logger.warning("    ⏭ No tags found from any source.")
    return []


# ----------------------------------------------------------------------
# Scanning functions
# ----------------------------------------------------------------------
def check_album(album_path, scan_mode):
    need_process = False
    for filename in os.listdir(album_path):
        filepath = os.path.join(album_path, filename)
        if not os.path.isfile(filepath):
            continue
        ext = os.path.splitext(filename)[1].lower()
        if ext not in HANDLERS:
            continue

        try:
            audio = File(filepath, easy=True)
            if audio is None:
                handler = HANDLERS.get(ext)
                if handler:
                    audio = handler(filepath)
                else:
                    continue

            # Extract genres, splitting by commas for all formats
            genre_tags = []
            if isinstance(audio, MP4):
                genre_field = audio.get("\xa9gen", [])
                if isinstance(genre_field, list):
                    for item in genre_field:
                        if item:
                            # Split each item by commas (our stored format)
                            for g in item.split(","):
                                g = g.strip()
                                if g:
                                    genre_tags.append(g)
                else:
                    # Fallback if not a list
                    genre_str = str(genre_field)
                    if genre_str:
                        for g in genre_str.split(","):
                            g = g.strip()
                            if g:
                                genre_tags.append(g)
            else:
                genre_field = audio.get("genre", "")
                if genre_field:
                    if isinstance(genre_field, list):
                        for item in genre_field:
                            if item:
                                for g in item.split(","):
                                    g = g.strip()
                                    if g:
                                        genre_tags.append(g)
                    else:
                        for g in genre_field.split(","):
                            g = g.strip()
                            if g:
                                genre_tags.append(g)

            tag_count = len(genre_tags)
            if scan_mode == "strict" and tag_count < 5:
                need_process = True
            elif scan_mode == "lenient" and tag_count == 0:
                need_process = True

        except Exception as e:
            logger.error(f"      ⚠ Error reading {filename}: {e}")

    return need_process


def scan_library(music_root, scan_mode):
    all_albums = []
    to_process = []

    for artist_name in sorted(os.listdir(music_root)):
        if artist_name.startswith("_"):
            continue
        artist_path = os.path.join(music_root, artist_name)
        if not os.path.isdir(artist_path):
            continue

        for album_folder in sorted(os.listdir(artist_path)):
            album_path = os.path.join(artist_path, album_folder)
            if not os.path.isdir(album_path):
                continue

            cleaned = clean_album_name(album_folder)
            all_albums.append((artist_name, album_folder, cleaned))

            logger.info(f"\n🔍 Scanning: {artist_name} - {album_folder}")
            if check_album(album_path, scan_mode):
                logger.info(f"   → Album needs processing")
                to_process.append((artist_name, album_folder, cleaned))
            else:
                logger.info(f"   → Album does NOT need processing")

    return all_albums, to_process


# ----------------------------------------------------------------------
# Retagging
# ----------------------------------------------------------------------
def retag_album(album_path, manual_genres, api_key, user_agent, genre_set, max_genres):
    if not os.path.isdir(album_path) or not is_album_folder(album_path):
        logger.error(f"❌ Error: {album_path} is not a valid album folder.")
        return False

    artist, cleaned_album = extract_artist_album_from_path(album_path)
    logger.info(f"\n🔄 Retagging album: {artist} - {cleaned_album}")

    if manual_genres:
        genres = manual_genres[:max_genres]
        logger.info(f"   Using manual genres: {', '.join(genres)}")
        write_genre_to_files(album_path, genres, max_genres)
        return True

    allow_artist = artist != "Various Artists"
    tags = fetch_all_tags(artist, cleaned_album, api_key, user_agent, allow_artist)
    if not tags:
        logger.warning("   ❌ No tags found.")
        return False

    matching_genres = get_matching_genres(tags, genre_set)
    if not matching_genres:
        logger.warning("   ⚠ No matching genres.")
        return False

    logger.info(f"   ✓ Matching genres: {', '.join(matching_genres)}")
    write_genre_to_files(album_path, matching_genres, max_genres)
    return True


def retag_artist(artist_path, api_key, user_agent, genre_set, max_genres):
    if not os.path.isdir(artist_path):
        logger.error(f"❌ Error: {artist_path} is not a directory.")
        return False

    albums = [
        os.path.join(artist_path, entry)
        for entry in os.listdir(artist_path)
        if os.path.isdir(os.path.join(artist_path, entry))
        and is_album_folder(os.path.join(artist_path, entry))
    ]
    if not albums:
        logger.info(f"⚠ No album folders found under {artist_path}")
        return False

    success = True
    for album_path in sorted(albums):
        if not retag_album(
            album_path, None, api_key, user_agent, genre_set, max_genres
        ):
            success = False
    return success


# ----------------------------------------------------------------------
# Clean genre functions
# ----------------------------------------------------------------------
def clean_file(filepath):
    if not os.path.isfile(filepath):
        return False
    ext = os.path.splitext(filepath)[1].lower()
    if ext not in HANDLERS:
        return False
    try:
        audio = File(filepath, easy=True)
        if audio is None:
            handler = HANDLERS.get(ext)
            if handler:
                audio = handler(filepath)
            else:
                return False
        if isinstance(audio, MP4):
            if "\xa9gen" in audio:
                del audio["\xa9gen"]
        else:
            if "genre" in audio:
                del audio["genre"]
        audio.save()
        logger.info(f"✓ Cleaned genres from: {os.path.basename(filepath)}")
        return True
    except Exception as e:
        logger.error(f"✗ Error cleaning {filepath}: {e}")
        return False


def clean_album(album_path):
    if not os.path.isdir(album_path):
        return False
    success = True
    for filename in os.listdir(album_path):
        filepath = os.path.join(album_path, filename)
        if (
            os.path.isfile(filepath)
            and os.path.splitext(filename)[1].lower() in HANDLERS
        ):
            if not clean_file(filepath):
                success = False
    return success


def clean_artist(artist_path):
    if not os.path.isdir(artist_path):
        return False
    albums = [
        os.path.join(artist_path, entry)
        for entry in os.listdir(artist_path)
        if os.path.isdir(os.path.join(artist_path, entry))
        and is_album_folder(os.path.join(artist_path, entry))
    ]
    if not albums:
        logger.warning(f"⚠ No album folders found under {artist_path}")
        return False
    success = True
    for album_path in albums:
        logger.info(f"Cleaning album: {os.path.basename(album_path)}")
        if not clean_album(album_path):
            success = False
    return success


# ----------------------------------------------------------------------
# File metadata (with mood and year support)
# ----------------------------------------------------------------------
def get_file_tags(filepath):
    ext = os.path.splitext(filepath)[1].lower()
    if ext not in HANDLERS:
        return None
    try:
        audio = File(filepath, easy=True)
        if audio is None:
            handler = HANDLERS.get(ext)
            if handler:
                audio = handler(filepath)
            else:
                return None

        result = {}
        if isinstance(audio, MP4):
            result["artist"] = (
                audio.get("\xa9ART", [""])[0] if "\xa9ART" in audio else ""
            )
            result["album"] = (
                audio.get("\xa9alb", [""])[0] if "\xa9alb" in audio else ""
            )
            result["title"] = (
                audio.get("\xa9nam", [""])[0] if "\xa9nam" in audio else ""
            )
            genre_field = audio.get("\xa9gen", [""])[0] if "\xa9gen" in audio else ""
            if isinstance(genre_field, list):
                genre_field = ",".join(genre_field)
            result["genre"] = normalize_genre_string(genre_field) if genre_field else ""
            result["mood"] = audio.get("\xa9moo", [""])[0] if "\xa9moo" in audio else ""
            if not result["mood"]:
                for key in audio.keys():
                    if key.startswith("----:com.apple.iTunes:MOOD"):
                        result["mood"] = audio[key][0] if audio[key] else ""
                        break
            result["year"] = audio.get("\xa9day", [""])[0] if "\xa9day" in audio else ""
        else:
            result["artist"] = audio.get("artist", [""])[0] if "artist" in audio else ""
            result["album"] = audio.get("album", [""])[0] if "album" in audio else ""
            result["title"] = audio.get("title", [""])[0] if "title" in audio else ""
            genre_field = audio.get("genre", [""])[0] if "genre" in audio else ""
            result["genre"] = normalize_genre_string(genre_field) if genre_field else ""
            result["mood"] = audio.get("mood", [""])[0] if "mood" in audio else ""
            if not result["mood"] and "TMOO" in audio:
                result["mood"] = audio["TMOO"][0] if audio["TMOO"] else ""
            result["year"] = audio.get("date", [""])[0] if "date" in audio else ""
            if not result["year"]:
                result["year"] = audio.get("year", [""])[0] if "year" in audio else ""
            if not result["year"] and "TYER" in audio:
                result["year"] = audio["TYER"][0] if audio["TYER"] else ""
        return result
    except Exception as e:
        logger.error(f"Error reading tags from {filepath}: {e}")
        return None


def set_file_tags(filepath, tags):
    ext = os.path.splitext(filepath)[1].lower()
    if ext not in HANDLERS:
        return False
    try:
        audio = File(filepath, easy=True)
        if audio is None:
            handler = HANDLERS.get(ext)
            if handler:
                audio = handler(filepath)
            else:
                return False

        if isinstance(audio, MP4):
            if "artist" in tags:
                audio["\xa9ART"] = [tags["artist"]]
            if "album" in tags:
                audio["\xa9alb"] = [tags["album"]]
            if "title" in tags:
                audio["\xa9nam"] = [tags["title"]]
            if "genre" in tags:
                audio["\xa9gen"] = [tags["genre"]]
            if "mood" in tags:
                audio["\xa9moo"] = [tags["mood"]]
            if "year" in tags:
                audio["\xa9day"] = [tags["year"]]
        else:
            if "artist" in tags:
                audio["artist"] = tags["artist"]
            if "album" in tags:
                audio["album"] = tags["album"]
            if "title" in tags:
                audio["title"] = tags["title"]
            if "genre" in tags:
                audio["genre"] = tags["genre"]
            if "mood" in tags:
                if hasattr(audio, "TMOO"):
                    audio["TMOO"] = tags["mood"]
                else:
                    audio["mood"] = tags["mood"]
            if "year" in tags:
                if hasattr(audio, "TYER"):
                    audio["TYER"] = tags["year"]
                else:
                    audio["date"] = tags["year"]
        audio.save()
        return True
    except Exception as e:
        logger.error(f"Error writing tags to {filepath}: {e}")
        return False


# ----------------------------------------------------------------------
# Aggregation functions
# ----------------------------------------------------------------------
def _collect_tags_from_path(path, recursive=True):
    if os.path.isfile(path) and os.path.splitext(path)[1].lower() in HANDLERS:
        yield path
    elif os.path.isdir(path):
        for root, dirs, files in os.walk(path):
            for file in files:
                if os.path.splitext(file)[1].lower() in HANDLERS:
                    yield os.path.join(root, file)
            if not recursive:
                break


def get_artist_summary(artist_path):
    result = {"genres": set(), "moods": set(), "years": set()}
    for filepath in _collect_tags_from_path(artist_path, recursive=True):
        tags = get_file_tags(filepath)
        if tags:
            if tags["genre"]:
                for g in tags["genre"].split(","):
                    g = g.strip()
                    if g:
                        result["genres"].add(g)
            if tags["mood"]:
                result["moods"].add(tags["mood"])
            if tags["year"]:
                result["years"].add(tags["year"])
    return {k: sorted(list(v)) for k, v in result.items()}


def get_album_summary(album_path):
    result = {"genres": set(), "moods": set(), "years": set(), "track_count": 0}
    track_count = 0
    for filepath in _collect_tags_from_path(album_path, recursive=False):
        track_count += 1
        tags = get_file_tags(filepath)
        if tags:
            if tags["genre"]:
                for g in tags["genre"].split(","):
                    g = g.strip()
                    if g:
                        result["genres"].add(g)
            if tags["mood"]:
                result["moods"].add(tags["mood"])
            if tags["year"]:
                result["years"].add(tags["year"])
    result["track_count"] = track_count
    return {k: sorted(list(v)) if isinstance(v, set) else v for k, v in result.items()}


# ----------------------------------------------------------------------
# Bulk update
# ----------------------------------------------------------------------
def bulk_update_artist(artist_path, updates):
    if "genre" in updates:
        updates["genre"] = normalize_genre_string(updates["genre"])
    success = True
    for filepath in _collect_tags_from_path(artist_path, recursive=True):
        current = get_file_tags(filepath)
        if not current:
            continue
        new_tags = {}
        for key in ["genre", "mood", "year"]:
            if key in updates:
                new_tags[key] = updates[key]
            else:
                new_tags[key] = current.get(key, "")
        if not set_file_tags(filepath, new_tags):
            success = False
    return success


def bulk_update_album(album_path, updates):
    if "genre" in updates:
        updates["genre"] = normalize_genre_string(updates["genre"])
    success = True
    for filepath in _collect_tags_from_path(album_path, recursive=False):
        current = get_file_tags(filepath)
        if not current:
            continue
        new_tags = {}
        for key in ["genre", "mood", "year"]:
            if key in updates:
                new_tags[key] = updates[key]
            else:
                new_tags[key] = current.get(key, "")
        if not set_file_tags(filepath, new_tags):
            success = False
    return success


# ----------------------------------------------------------------------
# Artist merging
# ----------------------------------------------------------------------
def merge_artists(
    source_artist_path, target_artist_path, overwrite=False, update_tags=True
):
    if not os.path.isdir(source_artist_path):
        return {"success": False, "error": "Source artist folder not found"}
    if not os.path.isdir(target_artist_path):
        try:
            os.makedirs(target_artist_path)
        except Exception as e:
            return {"success": False, "error": f"Cannot create target: {e}"}

    conflicts = []
    tag_update_failures = []
    target_artist_name = os.path.basename(target_artist_path)

    if update_tags:
        for root, dirs, files in os.walk(source_artist_path):
            for file in files:
                filepath = os.path.join(root, file)
                if os.path.splitext(filepath)[1].lower() not in HANDLERS:
                    continue
                try:
                    tags = get_file_tags(filepath)
                    if tags and tags.get("artist") != target_artist_name:
                        tags["artist"] = target_artist_name
                        if not set_file_tags(filepath, tags):
                            tag_update_failures.append(filepath)
                except Exception as e:
                    tag_update_failures.append(filepath)
                    logger.warning(
                        f"Warning: Could not update artist tag for {filepath}: {e}"
                    )

        if tag_update_failures:
            logger.error(
                f"⚠ Tag update failed for {len(tag_update_failures)} files. They will not be moved."
            )

    moved_files = []
    for root, dirs, files in os.walk(source_artist_path):
        rel_path = os.path.relpath(root, source_artist_path)
        target_dir = (
            os.path.join(target_artist_path, rel_path)
            if rel_path != "."
            else target_artist_path
        )
        if not os.path.exists(target_dir):
            os.makedirs(target_dir, exist_ok=True)

        for file in files:
            src_file = os.path.join(root, file)
            if update_tags and src_file in tag_update_failures:
                continue

            dst_file = os.path.join(target_dir, file)
            if os.path.exists(dst_file) and not overwrite:
                conflicts.append(dst_file)
            else:
                try:
                    shutil.move(src_file, dst_file)
                    moved_files.append(dst_file)
                except Exception as e:
                    return {
                        "success": False,
                        "error": f"Failed to move {src_file}: {e}",
                    }

        for dir in dirs:
            src_dir = os.path.join(root, dir)
            dst_dir = os.path.join(target_dir, dir)
            if os.path.exists(dst_dir) and not overwrite:
                conflicts.append(dst_dir)
            else:
                try:
                    shutil.move(src_file, dst_file)
                except Exception as e:
                    return {"success": False, "error": f"Failed to move {src_dir}: {e}"}

    try:
        os.rmdir(source_artist_path)
    except OSError:
        pass

    result = {"success": True, "conflicts": conflicts}
    if tag_update_failures:
        result["tag_failures"] = tag_update_failures
    return result


# ----------------------------------------------------------------------
# Genre Stats
# ----------------------------------------------------------------------
def scan_genre_stats(music_root, genre_set, rare_threshold=5):
    """
    Scan the entire music library and return comprehensive genre statistics.

    - Every genre in `genre_set` (the master list) will appear in `genre_counts`,
      even with a count of 0.
    - Genres found in files but not in the master list are also included in `genre_counts`.
    - Returns a `master_genres` list for the front-end.
    """
    # Counters for found genres (only from files)
    found_counts = {}
    tracks_without_genre = 0
    total_tracks = 0
    albums_scanned = 0

    # Walk the library
    for artist_name in sorted(os.listdir(music_root)):
        artist_path = os.path.join(music_root, artist_name)
        if not os.path.isdir(artist_path):
            continue
        for album_folder in sorted(os.listdir(artist_path)):
            album_path = os.path.join(artist_path, album_folder)
            if not os.path.isdir(album_path):
                continue
            if not is_album_folder(album_path):
                continue
            albums_scanned += 1

            for filename in os.listdir(album_path):
                filepath = os.path.join(album_path, filename)
                if not os.path.isfile(filepath):
                    continue
                ext = os.path.splitext(filename)[1].lower()
                if ext not in HANDLERS:
                    continue
                total_tracks += 1

                tags = get_file_tags(filepath)
                if not tags:
                    continue

                genre_str = tags.get("genre", "")
                if not genre_str:
                    tracks_without_genre += 1
                    continue

                for g in genre_str.split(","):
                    g = g.strip().lower()
                    if g:
                        found_counts[g] = found_counts.get(g, 0) + 1

    # Build the final `genre_counts` dictionary:
    #   - start with all master genres at 0
    #   - update with counts from `found_counts` (overwrites 0 for those that exist)
    genre_counts = {genre.lower(): 0 for genre in genre_set}
    for genre, count in found_counts.items():
        genre_counts[genre] = count

    # List of master genres (preserve original casing from genre_set)
    master_genres_list = sorted(list(genre_set))

    # Genres not in master list (those in found_counts but not in genre_set)
    genres_not_in_master = {g: c for g, c in found_counts.items() if g not in genre_set}

    # Unique genres = any genre with count > 0
    unique_genres = sum(1 for count in genre_counts.values() if count > 0)

    # Master coverage: percentage of master genres that appear at least once
    if genre_set:
        master_covered = sum(1 for g in genre_set if genre_counts[g.lower()] > 0)
        master_coverage_percent = (master_covered / len(genre_set)) * 100
    else:
        master_coverage_percent = 0.0

    # Rare genres: master genres with 0 < count <= rare_threshold
    rare_genres = [
        (g, genre_counts[g.lower()])
        for g in genre_set
        if 0 < genre_counts[g.lower()] <= rare_threshold
    ]
    rare_genres.sort(key=lambda x: x[1])

    # Top genres: only consider those with count > 0
    top_genres = sorted(
        [(g, c) for g, c in genre_counts.items() if c > 0],
        key=lambda x: x[1],
        reverse=True,
    )[:20]

    return {
        "total_tracks": total_tracks,
        "total_albums": albums_scanned,
        "unique_genres": unique_genres,
        "tracks_without_genre": tracks_without_genre,
        "genre_counts": genre_counts,  # includes zeros for all master genres
        "master_genres": master_genres_list,  # NEW: front-end uses this
        "genres_not_in_master": genres_not_in_master,
        "master_coverage_percent": master_coverage_percent,
        "rare_genres": rare_genres,
        "top_genres": top_genres,
    }


# ----------------------------------------------------------------------
# Mood Stats
# ----------------------------------------------------------------------
def scan_mood_stats(music_root, mood_set, rare_threshold=5):
    """
    Scan the entire music library and return comprehensive mood statistics.

    - Every mood in `mood_set` (the master list) will appear in `mood_counts`,
      even with a count of 0.
    - Moods found in files but not in the master list are also included in `mood_counts`.
    - Returns a `master_moods` list for the front-end.
    """
    # Counters for found moods (only from files)
    found_counts = {}
    tracks_without_mood = 0
    total_tracks = 0
    albums_scanned = 0

    # Walk the library
    for artist_name in sorted(os.listdir(music_root)):
        artist_path = os.path.join(music_root, artist_name)
        if not os.path.isdir(artist_path):
            continue
        for album_folder in sorted(os.listdir(artist_path)):
            album_path = os.path.join(artist_path, album_folder)
            if not os.path.isdir(album_path):
                continue
            if not is_album_folder(album_path):
                continue
            albums_scanned += 1

            for filename in os.listdir(album_path):
                filepath = os.path.join(album_path, filename)
                if not os.path.isfile(filepath):
                    continue
                ext = os.path.splitext(filename)[1].lower()
                if ext not in HANDLERS:
                    continue
                total_tracks += 1

                tags = get_file_tags(filepath)
                if not tags:
                    continue

                mood_str = tags.get("mood", "")
                if not mood_str:
                    tracks_without_mood += 1
                    continue

                for m in mood_str.split(","):
                    m = m.strip().lower()
                    if m:
                        found_counts[m] = found_counts.get(m, 0) + 1

    # Build the final `mood_counts` dictionary:
    #   - start with all master moods at 0
    #   - update with counts from `found_counts` (overwrites 0 for those that exist)
    mood_counts = {mood.lower(): 0 for mood in mood_set}
    for mood, count in found_counts.items():
        mood_counts[mood] = count

    # List of master moods (preserve original casing from mood_set)
    master_moods_list = sorted(list(mood_set))

    # Moods not in master list (those in found_counts but not in mood_set)
    moods_not_in_master = {m: c for m, c in found_counts.items() if m not in mood_set}

    # Unique moods = any mood with count > 0
    unique_moods = sum(1 for count in mood_counts.values() if count > 0)

    # Master coverage: percentage of master moods that appear at least once
    if mood_set:
        master_covered = sum(1 for m in mood_set if mood_counts[m.lower()] > 0)
        master_coverage_percent = (master_covered / len(mood_set)) * 100
    else:
        master_coverage_percent = 0.0

    # Rare moods: master moods with 0 < count <= rare_threshold
    rare_moods = [
        (m, mood_counts[m.lower()])
        for m in mood_set
        if 0 < mood_counts[m.lower()] <= rare_threshold
    ]
    rare_moods.sort(key=lambda x: x[1])

    # Top moods: only consider those with count > 0
    top_moods = sorted(
        [(m, c) for m, c in mood_counts.items() if c > 0],
        key=lambda x: x[1],
        reverse=True,
    )[:20]

    return {
        "total_tracks": total_tracks,
        "total_albums": albums_scanned,
        "unique_moods": unique_moods,
        "tracks_without_mood": tracks_without_mood,
        "mood_counts": mood_counts,  # includes zeros for all master moods
        "master_moods": master_moods_list,  # NEW: front-end uses this
        "moods_not_in_master": moods_not_in_master,
        "master_coverage_percent": master_coverage_percent,
        "rare_moods": rare_moods,
        "top_moods": top_moods,
    }


def batch_replace_genre(music_root, old_genre, new_genre):
    old_genre_lower = old_genre.strip().lower()
    new_genre_norm = normalize_genre_string(new_genre)
    files_updated = 0
    errors = []

    for filepath in _collect_tags_from_path(music_root, recursive=True):
        try:
            tags = get_file_tags(filepath)
            if not tags or not tags.get("genre"):
                continue

            genre_str = tags["genre"]
            genres = [g.strip() for g in genre_str.split(",") if g.strip()]
            modified = False
            new_genres = []
            for g in genres:
                if g.lower() == old_genre_lower:
                    new_genres.append(new_genre_norm)
                    modified = True
                else:
                    new_genres.append(g)

            if modified:
                unique_genres = []
                seen = set()
                for g in new_genres:
                    if g.lower() not in seen:
                        unique_genres.append(g)
                        seen.add(g.lower())
                updated_genre_str = ",".join(unique_genres)
                if set_file_tags(filepath, {"genre": updated_genre_str}):
                    files_updated += 1
                else:
                    errors.append(f"Failed to write: {filepath}")
        except Exception as e:
            errors.append(f"Error processing {filepath}: {e}")

    return files_updated, errors


def batch_delete_genre(music_root, genre_to_delete):
    genre_lower = genre_to_delete.strip().lower()
    files_updated = 0
    errors = []

    for filepath in _collect_tags_from_path(music_root, recursive=True):
        try:
            tags = get_file_tags(filepath)
            if not tags or not tags.get("genre"):
                continue

            genre_str = tags["genre"]
            genres = [g.strip() for g in genre_str.split(",") if g.strip()]
            new_genres = [g for g in genres if g.lower() != genre_lower]

            if len(new_genres) != len(genres):
                if new_genres:
                    updated_genre_str = ",".join(new_genres)
                    if set_file_tags(filepath, {"genre": updated_genre_str}):
                        files_updated += 1
                    else:
                        errors.append(f"Failed to write: {filepath}")
                else:
                    if set_file_tags(filepath, {"genre": ""}):
                        files_updated += 1
                    else:
                        errors.append(f"Failed to clear genre: {filepath}")
        except Exception as e:
            errors.append(f"Error processing {filepath}: {e}")

    return files_updated, errors


def batch_replace_mood(music_root, old_mood, new_mood):
    old_mood_lower = old_mood.strip().lower()
    new_mood_norm = new_mood.strip().lower()
    files_updated = 0
    errors = []

    for filepath in _collect_tags_from_path(music_root, recursive=True):
        try:
            tags = get_file_tags(filepath)
            if not tags or not tags.get("mood"):
                continue

            mood_str = tags["mood"]
            moods = [m.strip() for m in mood_str.split(",") if m.strip()]
            modified = False
            new_moods = []
            for m in moods:
                if m.lower() == old_mood_lower:
                    new_moods.append(new_mood_norm)
                    modified = True
                else:
                    new_moods.append(m)

            if modified:
                unique_moods = []
                seen = set()
                for m in new_moods:
                    if m.lower() not in seen:
                        unique_moods.append(m)
                        seen.add(m.lower())
                updated_mood_str = ",".join(unique_moods)
                if set_file_tags(filepath, {"mood": updated_mood_str}):
                    files_updated += 1
                else:
                    errors.append(f"Failed to write: {filepath}")
        except Exception as e:
            errors.append(f"Error processing {filepath}: {e}")

    return files_updated, errors


def batch_delete_mood(music_root, mood_to_delete):
    mood_lower = mood_to_delete.strip().lower()
    files_updated = 0
    errors = []

    for filepath in _collect_tags_from_path(music_root, recursive=True):
        try:
            tags = get_file_tags(filepath)
            if not tags or not tags.get("mood"):
                continue

            mood_str = tags["mood"]
            moods = [m.strip() for m in mood_str.split(",") if m.strip()]
            new_moods = [m for m in moods if m.lower() != mood_lower]

            if len(new_moods) != len(moods):
                if new_moods:
                    updated_mood_str = ",".join(new_moods)
                    if set_file_tags(filepath, {"mood": updated_mood_str}):
                        files_updated += 1
                    else:
                        errors.append(f"Failed to write: {filepath}")
                else:
                    if set_file_tags(filepath, {"mood": ""}):
                        files_updated += 1
                    else:
                        errors.append(f"Failed to clear mood: {filepath}")
        except Exception as e:
            errors.append(f"Error processing {filepath}: {e}")

    return files_updated, errors


def load_normalization_rules(rules_file):
    """Load variant->canon mapping from rules file."""
    if not os.path.exists(rules_file):
        return {}
    try:
        with open(rules_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        variant_to_canon = {}
        for rule in data.get("rules", []):
            canon = rule.get("canon", "").strip().lower()
            if not canon:
                continue
            for v in rule.get("variants", []):
                v_lower = v.strip().lower()
                if v_lower:
                    variant_to_canon[v_lower] = canon
        return variant_to_canon
    except Exception as e:
        logger.error(f"Failed to load normalization rules: {e}")
        return {}


def save_normalization_rules(rules_file, rules_list):
    """Save rules list to JSON file."""
    os.makedirs(os.path.dirname(rules_file), exist_ok=True)
    with open(rules_file, "w", encoding="utf-8") as f:
        json.dump({"rules": rules_list}, f, indent=2)


def normalize_genres_in_library(music_root, variant_to_canon):
    """
    Scan all music files, replace variant genres with canonical names.
    Returns (files_updated, total_files_processed, errors)
    """
    files_updated = 0
    total_processed = 0
    errors = []
    for filepath in _collect_tags_from_path(music_root, recursive=True):
        total_processed += 1
        try:
            tags = get_file_tags(filepath)
            if not tags or not tags.get("genre"):
                continue
            genre_str = tags["genre"]
            genres = [g.strip() for g in genre_str.split(",") if g.strip()]
            if not genres:
                continue
            new_genres = []
            changed = False
            for g in genres:
                g_lower = g.lower()
                if g_lower in variant_to_canon:
                    canon = variant_to_canon[g_lower]
                    if canon != g_lower:
                        new_genres.append(canon)
                        changed = True
                    else:
                        new_genres.append(g)
                else:
                    new_genres.append(g)
            if changed:
                # Deduplicate preserving order
                seen = set()
                deduped = []
                for ng in new_genres:
                    if ng.lower() not in seen:
                        deduped.append(ng)
                        seen.add(ng.lower())
                updated_genre_str = ",".join(deduped)
                if set_file_tags(filepath, {"genre": updated_genre_str}):
                    files_updated += 1
                else:
                    errors.append(f"Failed to write: {filepath}")
        except Exception as e:
            errors.append(f"Error processing {filepath}: {e}")
    return files_updated, total_processed, errors
