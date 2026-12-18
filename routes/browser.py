"""
Browser routes blueprint: browser_root, browser_artist, browser_album,
browser_track, browser_search, browser_artist_edit, browser_album_edit,
serve_music, /api/browse, /api/tags, /api/retag, /api/clean.
"""

import os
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
from services.background import background_executor
from services.cache import refresh_genre_stats

browser_bp = Blueprint("browser", __name__)


# ----------------------------------------------------------------------
# Page routes
# ----------------------------------------------------------------------
@browser_bp.route("/browser")
def browser_redirect():
    return redirect(url_for("browser.browser_root"))


@browser_bp.route("/browser/")
def browser_root():
    return render_template("browser_root.html")


@browser_bp.route("/browser/artist/<artist_name>")
def browser_artist(artist_name):
    return render_template("browser_artist.html", artist=artist_name)


@browser_bp.route("/browser/album/<artist_name>/<album_name>")
def browser_album(artist_name, album_name):
    artist_name = unescape_path(artist_name)
    album_name = unescape_path(album_name)
    return render_template("browser_album.html", artist=artist_name, album=album_name)


@browser_bp.route("/browser/track/<artist_name>/<album_name>/<track_name>")
def browser_track(artist_name, album_name, track_name):
    artist_name = unescape_path(artist_name)
    album_name = unescape_path(album_name)
    track_name = unescape_path(track_name)
    return render_template(
        "browser_track.html", artist=artist_name, album=album_name, track=track_name
    )


@browser_bp.route("/browser/search/")
def browser_search():
    q = request.args.get("q", "").strip()
    return render_template("browser_search.html", query=q)


@browser_bp.route("/browser/artist/edit/<artist_name>")
def browser_artist_edit(artist_name):
    artist_name = unescape_path(artist_name)
    return render_template("browser_artist_edit.html", artist=artist_name)


@browser_bp.route("/browser/album/edit/<artist_name>/<album_name>")
def browser_album_edit(artist_name, album_name):
    artist_name = unescape_path(artist_name)
    album_name = unescape_path(album_name)
    return render_template("browser_album_edit.html", artist=artist_name, album=album_name)


# ----------------------------------------------------------------------
# API: Serve music files
# ----------------------------------------------------------------------
@browser_bp.route("/music/<path:filename>")
def serve_music(filename):
    filename = unescape_path(filename)
    full_path = os.path.join(Config.MUSIC_ROOT, filename)
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        abort(403)
    if not os.path.isfile(full_path):
        abort(404)
    return send_from_directory(Config.MUSIC_ROOT, filename)


# ----------------------------------------------------------------------
# API: Browse filesystem
# ----------------------------------------------------------------------
@browser_bp.route("/api/browse")
def browse():
    path = request.args.get("path", "")
    # Decode HTML entities (e.g., & -> &)
    import html
    path = html.unescape(path)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, path))
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.exists(full_path):
        return jsonify({"error": "Path not found"}), 404

    if os.path.isfile(full_path):
        tags = tagger.get_file_tags(full_path)
        return jsonify(
            {
                "type": "file",
                "name": os.path.basename(full_path),
                "path": os.path.relpath(full_path, Config.MUSIC_ROOT),
                "tags": tags,
            }
        )
    else:
        items = []
        for entry in sorted(os.listdir(full_path)):
            entry_path = os.path.join(full_path, entry)
            rel_path = os.path.relpath(entry_path, Config.MUSIC_ROOT)
            if os.path.isdir(entry_path):
                items.append({"type": "directory", "name": entry, "path": rel_path})
            else:
                ext = os.path.splitext(entry)[1].lower()
                if ext in tagger.HANDLERS:
                    items.append({"type": "file", "name": entry, "path": rel_path})
        return jsonify(
            {
                "type": "directory",
                "name": os.path.basename(full_path),
                "path": os.path.relpath(full_path, Config.MUSIC_ROOT),
                "items": items,
            }
        )


# ----------------------------------------------------------------------
# API: Get/Set tags on a file
# ----------------------------------------------------------------------
@browser_bp.route("/api/tags", methods=["GET", "POST"])
def tags():
    path = request.args.get("path")
    if not path:
        return jsonify({"error": "Missing path"}), 400
    path = unescape_path(path)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, path))
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.isfile(full_path):
        return jsonify({"error": "Not a file"}), 400

    if request.method == "GET":
        tag_data = tagger.get_file_tags(full_path)
        return jsonify(tag_data)
    else:
        data = request.get_json()
        if not data:
            return jsonify({"error": "No data"}), 400
        allowed = ["artist", "album", "title", "genre", "mood", "year"]
        update = {k: v for k, v in data.items() if k in allowed}
        if not update:
            return jsonify({"error": "No valid fields to update"}), 400
        success = tagger.set_file_tags(full_path, update)
        if success:
            return jsonify({"message": "Tags updated"})
        else:
            return jsonify({"error": "Update failed"}), 500


# ----------------------------------------------------------------------
# API: Retag (background)
# ----------------------------------------------------------------------
@browser_bp.route("/api/retag", methods=["POST"])
def retag():
    data = request.get_json()
    path = data.get("path")
    genres_str = data.get("genres")
    if not path:
        return jsonify({"error": "Missing path"}), 400
    path = unescape_path(path)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, path))
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.exists(full_path):
        return jsonify({"error": "Path not found"}), 404

    manual_genres = (
        [g.strip().lower() for g in genres_str.split(",")] if genres_str else None
    )
    genre_set = tagger.load_genre_list(Config.GENRE_LIST_FILE, Config.GENRE_LIST_SEED)

    def do_retag():
        if os.path.isdir(full_path):
            if tagger.is_album_folder(full_path):
                success = tagger.retag_album(
                    full_path,
                    manual_genres,
                    Config.LASTFM_API_KEY,
                    Config.USER_AGENT,
                    genre_set,
                    Config.MAX_GENRES,
                )
            else:
                success = tagger.retag_artist(
                    full_path,
                    Config.LASTFM_API_KEY,
                    Config.USER_AGENT,
                    genre_set,
                    Config.MAX_GENRES,
                )
        else:
            current_app.logger.error(f"Retag called on file (not folder): {full_path}")
            return

        if success:
            background_executor.submit(refresh_genre_stats)
            current_app.logger.info(f"Retag completed for {full_path}")
        else:
            current_app.logger.error(f"Retag failed for {full_path}")

    background_executor.submit(do_retag)
    return jsonify({"message": "Retagging started in background"}), 202


# ----------------------------------------------------------------------
# API: Clean tags (background)
# ----------------------------------------------------------------------
@browser_bp.route("/api/clean", methods=["POST"])
def clean():
    data = request.get_json()
    path = data.get("path")
    if not path:
        return jsonify({"error": "Missing path"}), 400
    path = unescape_path(path)
    full_path = os.path.abspath(os.path.join(Config.MUSIC_ROOT, path))
    if not full_path.startswith(os.path.abspath(Config.MUSIC_ROOT)):
        return jsonify({"error": "Access denied"}), 403
    if not os.path.exists(full_path):
        return jsonify({"error": "Path not found"}), 404

    def do_clean():
        if os.path.isfile(full_path):
            success = tagger.clean_file(full_path)
        elif os.path.isdir(full_path):
            if tagger.is_album_folder(full_path):
                success = tagger.clean_album(full_path)
            else:
                success = tagger.clean_artist(full_path)
        else:
            current_app.logger.error(f"Invalid path type for clean: {full_path}")
            return

        if success:
            background_executor.submit(refresh_genre_stats)
            current_app.logger.info(f"Clean completed for {full_path}")
        else:
            current_app.logger.error(f"Clean failed for {full_path}")

    background_executor.submit(do_clean)
    return jsonify({"message": "Cleaning started in background"}), 202
