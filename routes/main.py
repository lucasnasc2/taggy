"""
Main routes blueprint: index, manual, status, logs, run_now, toggle_schedule,
now_playing, cover proxy, untagged, manual_tag, search, summary, bulk_update,
merge_artists, navidrome play/info, artist summary, stats page.
"""

import os
import json
from flask import (
    Blueprint,
    render_template,
    request,
    jsonify,
    send_from_directory,
    abort,
    redirect,
    url_for,
    current_app,
)
from config import Config
from services import tagger
from utils.helpers import unescape_path
from utils.logging_setup import tagger_logger
from services.background import background_executor
from services.tagging import (
    run_tagging_task,
    get_tagging_status,
    toggle_schedule as tagging_toggle_schedule,
    get_schedule_state,
    read_genre_list_file,
    write_genre_list_file,
    update_genre_list_file,
    remove_from_genre_list_file,
    load_mood_list_file,
    write_mood_list_file,
    load_normalization_rules,
    save_normalization_rules,
)
from services.ai_task_manager import (
    create_ai_task,
    update_ai_task,
    get_ai_task,
    start_ai_task_cleanup,
)

from services.cache import (
    refresh_genre_stats,
    refresh_mood_stats,
    get_cached_stats,
    get_cached_mood_stats,
    is_cache_stale,
    get_untagged_cache_data,
    get_untagged_cache_timestamp,
    trigger_untagged_cache_update,
    update_untagged_cache,
    start_untagged_cache_updater,
)
from services.navidrome import (
    get_now_playing,
    get_cover_art,
    search_album_cover,
    search_song,
    get_artist_info,
    get_artist_initials,
)

main_bp = Blueprint("main", __name__)


# ----------------------------------------------------------------------
# Page routes
# ----------------------------------------------------------------------
@main_bp.route("/")
def index():
    return render_template("index.html")


@main_bp.route("/manual")
def manual():
    return render_template("manual.html")


@main_bp.route("/stats")
def stats_page():
    return render_template("stats.html")


# ----------------------------------------------------------------------
# API: Status & Schedule
# ----------------------------------------------------------------------
@main_bp.route("/api/status")
def status():
    status_data = get_tagging_status()
    status_data["music_root"] = Config.MUSIC_ROOT
    status_data["scan_mode"] = Config.SCAN_MODE
    status_data["max_genres"] = Config.MAX_GENRES
    status_data["schedule_hours"] = Config.SCHEDULE_HOURS
    return jsonify(status_data)


@main_bp.route("/api/toggle_schedule", methods=["POST"])
def toggle_schedule():
    data = request.get_json()
    enable = data.get("enable", None)
    if enable is None:
        enabled, _ = get_schedule_state()
        enable = not enabled
    success = tagging_toggle_schedule(enable)
    if not success:
        return jsonify({"error": "Scheduler not available"}), 500
    enabled, _ = get_schedule_state()
    return jsonify({"enabled": enabled})


@main_bp.route("/api/run_now", methods=["POST"])
def run_now():
    status_data = get_tagging_status()
    if status_data["job_running"]:
        return jsonify({"error": "Job already running"}), 409
    background_executor.submit(run_tagging_task)
    return jsonify({"message": "Tagging job started"})


# ----------------------------------------------------------------------
# API: Logs
# ----------------------------------------------------------------------
@main_bp.route("/api/logs")
def get_logs():
    try:
        if not os.path.exists(Config.TAGGER_LOG_FILE):
            return jsonify({"logs": []})
        with open(Config.TAGGER_LOG_FILE, "r") as f:
            lines = f.readlines()
        return jsonify({"logs": lines[-500:]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ----------------------------------------------------------------------
# API: Now Playing & Cover Proxy
# ----------------------------------------------------------------------
@main_bp.route("/api/now_playing")
def now_playing():
    entries = get_now_playing()
    result = []
    for e in entries:
        path = e.get("path", "")
        artist_folder = path.split("/")[0] if "/" in path else ""
        track_filename = path.split("/")[-1] if "/" in path else ""

        year = e.get("year")
        album_name = e.get("album", "")
        if year and album_name:
            album_folder = f"{year} - {album_name}"
        else:
            parts = path.split("/")
            album_folder = parts[1] if len(parts) > 1 else ""

        result.append(
            {
                "username": e.get("username", "Unknown"),
                "title": e.get("title", ""),
                "artist": e.get("artist", ""),
                "album": album_name,
                "artist_folder": artist_folder,
                "album_folder": album_folder,
                "track_filename": track_filename,
                "playerName": e.get("playerName", ""),
                "minutesAgo": e.get("minutesAgo", 0),
                "coverArt": e.get("coverArt", ""),
            }
        )
    return jsonify(result)


@main_bp.route("/api/cover/<cover_id>")
def proxy_cover(cover_id):
    try:
        content, content_type = get_cover_art(cover_id)
        return (content, 200, {"Content-Type": content_type})
    except Exception as e:
        current_app.logger.error(f"Cover proxy error: {e}")
        abort(404)


@main_bp.route("/api/album_cover")
def album_cover():
    artist = request.args.get("artist")
    album = request.args.get("album")
    if not artist or not album:
        abort(400)

    try:
        cover_id = search_album_cover(artist, album)
        if not cover_id:
            abort(404)
        return redirect(url_for("main.proxy_cover", cover_id=cover_id))
    except Exception as e:
        current_app.logger.error(f"Album cover lookup failed: {e}")
        abort(404)


# ----------------------------------------------------------------------
# API: Untagged albums
# ----------------------------------------------------------------------
@main_bp.route("/api/untagged")
def get_untagged():
    force = request.args.get("force", "false").lower() == "true"
    if force:
        trigger_untagged_cache_update()

    offset = int(request.args.get("offset", 0))
    limit = min(int(request.args.get("limit", 50)), 200)

    data = get_untagged_cache_data()
    timestamp = get_untagged_cache_timestamp()
    total = len(data)

    page = data[offset : offset + limit]

    return jsonify(
        {
            "albums": page,
            "total": total,
            "offset": offset,
            "limit": limit,
            "cache_timestamp": timestamp.isoformat() if timestamp else None,
        }
    )


@main_bp.route("/api/untagged/refresh", methods=["POST"])
def refresh_untagged():
    background_executor.submit(update_untagged_cache)
    return jsonify({"message": "Untagged cache refresh started"})


@main_bp.route("/api/unmatched_tags_cache")
def get_unmatched_tags_cache():
    cache_file = Config.UNMATCHED_TAGS_CACHE
    if not os.path.exists(cache_file):
        return jsonify({"unmatched": [], "timestamp": None})
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    master_genres = read_genre_list_file()
    master_lower = {g.lower() for g in master_genres}

    original_unmatched = data.get("unmatched", [])
    filtered_unmatched = [
        g for g in original_unmatched if g.lower() not in master_lower
    ]

    return jsonify(
        {"unmatched": filtered_unmatched, "timestamp": data.get("timestamp")}
    )


# ----------------------------------------------------------------------
# API: Manual tagging
# ----------------------------------------------------------------------
@main_bp.route("/api/manual_tag", methods=["POST"])
def manual_tag():
    data = request.get_json()
    artist = data.get("artist")
    album = data.get("album")
    genres_str = data.get("genres")
    if not all([artist, album, genres_str]):
        return jsonify({"error": "Missing fields"}), 400
    genres = [g.strip().lower() for g in genres_str.split(",") if g.strip()]
    if not genres:
        return jsonify({"error": "No valid genres"}), 400

    album_path = os.path.join(Config.MUSIC_ROOT, artist, album)
    if not os.path.isdir(album_path):
        cleaned_album = tagger.clean_album_name(album)
        found = None
        for folder in os.listdir(os.path.join(Config.MUSIC_ROOT, artist)):
            if tagger.clean_album_name(folder) == cleaned_album:
                found = folder
                break
        if found:
            album_path = os.path.join(Config.MUSIC_ROOT, artist, found)
        else:
            return jsonify({"error": "Album folder not found"}), 404

    success = tagger.retag_album(
        album_path,
        genres,
        Config.LASTFM_API_KEY,
        Config.USER_AGENT,
        tagger.load_genre_list(Config.GENRE_LIST_FILE, Config.GENRE_LIST_SEED),
        Config.MAX_GENRES,
    )
    if success:
        background_executor.submit(update_untagged_cache)
        background_executor.submit(refresh_genre_stats)
        return jsonify({"message": "Tags applied"})
    else:
        return jsonify({"error": "Tagging failed"}), 500


@main_bp.route("/api/remove_tags", methods=["POST"])
def remove_tags():
    data = request.get_json()
    artist = data.get("artist")
    album = data.get("album")
    if not all([artist, album]):
        return jsonify({"error": "Missing fields"}), 400

    album_path = os.path.join(Config.MUSIC_ROOT, artist, album)
    if not os.path.isdir(album_path):
        cleaned_album = tagger.clean_album_name(album)
        found = None
        for folder in os.listdir(os.path.join(Config.MUSIC_ROOT, artist)):
            if tagger.clean_album_name(folder) == cleaned_album:
                found = folder
                break
        if found:
            album_path = os.path.join(Config.MUSIC_ROOT, artist, found)
        else:
            return jsonify({"error": "Album folder not found"}), 404

    success = tagger.retag_album(
        album_path,
        [],
        Config.LASTFM_API_KEY,
        Config.USER_AGENT,
        tagger.load_genre_list(Config.GENRE_LIST_FILE, Config.GENRE_LIST_SEED),
        Config.MAX_GENRES,
    )
    if success:
        background_executor.submit(update_untagged_cache)
        background_executor.submit(refresh_genre_stats)
        return jsonify({"message": "Tags removed"})
    else:
        return jsonify({"error": "Tag removal failed"}), 500


# ----------------------------------------------------------------------
# API: Search
# ----------------------------------------------------------------------
@main_bp.route("/api/search")
def search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"artists": [], "albums": [], "tracks": [], "track_count": 0})

    genre_filter = None
    mood_filter = None
    if q.lower().startswith("genre:"):
        genre_filter = q[6:].strip().lower()
        q = ""
    elif q.lower().startswith("mood:"):
        mood_filter = q[5:].strip().lower()
        q = ""

    artists = []
    albums = []
    tracks = []
    limit_reached = False

    for root, dirs, files in os.walk(Config.MUSIC_ROOT):
        rel_root = os.path.relpath(root, Config.MUSIC_ROOT)
        depth = len(rel_root.split(os.sep)) if rel_root != "." else 0

        if not genre_filter and not mood_filter:
            if depth == 0:
                for d in dirs:
                    if q in d.lower():
                        artists.append({"name": d, "path": d})
            elif depth == 1:
                for d in dirs:
                    if q in d.lower():
                        albums.append(
                            {
                                "name": d,
                                "artist": os.path.basename(root),
                                "path": os.path.join(rel_root, d),
                            }
                        )
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                if ext in tagger.HANDLERS and q in f.lower():
                    if depth >= 2:
                        parts = rel_root.split(os.sep)
                        if len(parts) >= 2:
                            artist = parts[0]
                            album = parts[1]
                            tracks.append(
                                {
                                    "name": f,
                                    "artist": artist,
                                    "album": album,
                                    "path": os.path.join(rel_root, f),
                                }
                            )
                    elif depth == 1:
                        artist = os.path.basename(root)
                        tracks.append(
                            {
                                "name": f,
                                "artist": artist,
                                "album": "",
                                "path": os.path.join(rel_root, f),
                            }
                        )
        else:
            if depth >= 2:
                for f in files:
                    ext = os.path.splitext(f)[1].lower()
                    if ext not in tagger.HANDLERS:
                        continue
                    filepath = os.path.join(root, f)
                    tags = tagger.get_file_tags(filepath)
                    if tags:
                        if genre_filter and tags.get("genre"):
                            genres = [g.strip().lower() for g in tags["genre"].split(",")]
                            if genre_filter in genres:
                                if len(tracks) >= 200:
                                    limit_reached = True
                                    break
                                parts = rel_root.split(os.sep)
                                artist = parts[0]
                                album = parts[1]
                                tracks.append(
                                    {
                                        "name": f,
                                        "artist": artist,
                                        "album": album,
                                        "path": os.path.join(rel_root, f),
                                    }
                                )
                        if mood_filter and tags.get("mood", "").strip():
                            moods = [m.strip().lower() for m in tags["mood"].split(",")]
                            if mood_filter in moods:
                                if len(tracks) >= 200:
                                    limit_reached = True
                                    break
                                parts = rel_root.split(os.sep)
                                artist = parts[0]
                                album = parts[1]
                                tracks.append(
                                    {
                                        "name": f,
                                        "artist": artist,
                                        "album": album,
                                        "path": os.path.join(rel_root, f),
                                    }
                                )
                if limit_reached:
                    break

        if not genre_filter and not mood_filter:
            if len(artists) + len(albums) + len(tracks) > 200:
                break

    track_count = len(tracks)
    if limit_reached:
        track_count = "200+"

    if genre_filter or mood_filter:
        return jsonify({"artists": [], "albums": [], "tracks": tracks[:200], "track_count": track_count, "limit_reached": limit_reached})
    else:
        unique_albums = {}
        for a in albums:
            unique_albums[a["path"]] = a
        unique_tracks = {}
        for t in tracks:
            unique_tracks[t["path"]] = t
        return jsonify(
            {
                "artists": artists[:50],
                "albums": list(unique_albums.values())[:50],
                "tracks": list(unique_tracks.values())[:50],
                "track_count": track_count
            }
        )


# ----------------------------------------------------------------------
# API: Summary & Bulk Update
# ----------------------------------------------------------------------
@main_bp.route("/api/summary")
def summary():
    path = request.args.get("path")
    if not path:
        return jsonify({"error": "Missing path"}), 400
    path = unescape_path(path)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, path))
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.exists(full_path):
        return jsonify({"error": "Path not found"}), 404

    if os.path.dirname(full_path) == os.path.abspath(Config.MUSIC_ROOT):
        summary_data = tagger.get_artist_summary(full_path)
        return jsonify({"type": "artist", "summary": summary_data})
    elif tagger.is_album_folder(full_path):
        summary_data = tagger.get_album_summary(full_path)
        return jsonify({"type": "album", "summary": summary_data})
    else:
        return jsonify({"error": "Not an artist or album folder"}), 400


@main_bp.route("/api/bulk_update", methods=["POST"])
def bulk_update():
    data = request.get_json()
    path = data.get("path")
    updates = {
        k: v
        for k, v in data.get("updates", {}).items()
        if k in ["genre", "mood", "year"]
    }
    if not path or not updates:
        return jsonify({"error": "Missing path or updates"}), 400
    path = unescape_path(path)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, path))
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.exists(full_path):
        return jsonify({"error": "Path not found"}), 404

    if os.path.dirname(full_path) == os.path.abspath(Config.MUSIC_ROOT):
        success = tagger.bulk_update_artist(full_path, updates)
    elif tagger.is_album_folder(full_path):
        success = tagger.bulk_update_album(full_path, updates)
    else:
        return jsonify({"error": "Not an artist or album folder"}), 400

    if success:
        background_executor.submit(refresh_genre_stats)
        return jsonify({"message": "Bulk update completed"})
    else:
        return jsonify({"error": "Bulk update failed"}), 500


@main_bp.route("/api/merge_artists", methods=["POST"])
def merge_artists():
    data = request.get_json()
    source_path = data.get("source")
    target_path = data.get("target")
    overwrite = data.get("overwrite", False)
    if not source_path or not target_path:
        return jsonify({"error": "Missing source or target"}), 400
    source_path = unescape_path(source_path)
    target_path = unescape_path(target_path)
    full_source = os.path.abspath(os.path.join(Config.MUSIC_ROOT, source_path))
    full_target = os.path.abspath(os.path.join(Config.MUSIC_ROOT, target_path))
    if not full_source.startswith(
        os.path.abspath(Config.MUSIC_ROOT)
    ) or not full_target.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.isdir(full_source):
        return jsonify({"error": "Source is not a directory"}), 400
    result = tagger.merge_artists(full_source, full_target, overwrite, update_tags=True)
    return jsonify(result)


# ----------------------------------------------------------------------
# API: Navidrome integration
# ----------------------------------------------------------------------
@main_bp.route("/api/navidrome/play/<path:track_path>")
def navidrome_play(track_path):
    track_path = unescape_path(track_path)
    full_path = os.path.join(Config.MUSIC_ROOT, track_path)
    if not os.path.isfile(full_path):
        abort(404)

    tags = tagger.get_file_tags(full_path)
    if not tags:
        abort(500)
    artist = tags.get("artist", "")
    album = tags.get("album", "")
    title = tags.get("title", "")

    try:
        result = search_song(artist, album, title)
        if not result:
            abort(404)

        navidrome_url = Config.NAVIDROME_URL.rstrip("/")
        play_url = f"{navidrome_url}/app/#/album/{result['album_id']}/{result['track']}"
        return redirect(play_url)
    except Exception as e:
        current_app.logger.error(f"Navidrome play redirect failed: {e}")
        abort(500)


@main_bp.route("/api/navidrome/artist/<artist_name>/info")
def navidrome_artist_info(artist_name):
    artist_name = unescape_path(artist_name)

    artist_info = get_artist_info(artist_name)

    if not artist_info:
        initials = get_artist_initials(artist_name)
        return jsonify({
            "success": False,
            "artist": artist_name,
            "initials": initials,
            "photo_url": None,
            "albumCount": 0,
            "songCount": 0,
            "playCount": 0,
            "message": "Artist not found in Navidrome"
        })

    initials = get_artist_initials(artist_info["name"])

    return jsonify({
        "success": True,
        "artist": artist_info["name"],
        "initials": initials,
        "photo_url": artist_info["photo_url"],
        "albumCount": artist_info["albumCount"],
        "songCount": artist_info["songCount"],
        "playCount": artist_info["playCount"],
        "id": artist_info["id"]
    })


@main_bp.route("/api/artist/<artist_name>/summary")
def artist_summary(artist_name):
    artist_name = unescape_path(artist_name)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, artist_name))

    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.exists(full_path):
        return jsonify({"error": "Artist not found"}), 404

    summary_data = tagger.get_artist_summary(full_path)

    years_ribbon = " · ".join(str(year) for year in sorted(summary_data.get("years", [])))

    return jsonify({
        "success": True,
        "artist": artist_name,
        "genres": summary_data.get("genres", []),
        "years": summary_data.get("years", []),
        "years_ribbon": years_ribbon,
        "moods": summary_data.get("moods", []),
        "album_count": len([d for d in os.listdir(full_path)
                           if os.path.isdir(os.path.join(full_path, d))])
    })
