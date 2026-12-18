"""
Mood API routes blueprint: /api/mood*, /api/mood_stats, /api/mood_master_list,
moods pages, mood edit, mood analysis.
"""

import os
import json
import html
from flask import (
    Blueprint,
    render_template,
    request,
    jsonify,
    send_from_directory,
    abort,
    current_app,
)
from config import Config
from services import tagger
from services import ai_mood_analysis
from utils.helpers import unescape_path
from utils.logging_setup import tagger_logger
from services.background import background_executor
from services.tagging import (
    load_mood_list_file,
    write_mood_list_file,
)
from services.ai_task_manager import (
    create_ai_task,
    update_ai_task,
    get_ai_task,
)

from services.cache import (
    refresh_mood_stats,
    get_cached_mood_stats,
    is_cache_stale,
)

api_moods_bp = Blueprint("api_moods", __name__)


# ----------------------------------------------------------------------
# Page routes
# ----------------------------------------------------------------------
@api_moods_bp.route("/moods")
def moods_page():
    return render_template("moods.html")


@api_moods_bp.route("/moods/canon")
def moods_canon_page():
    return render_template("moods_canon.html")


@api_moods_bp.route("/mood/edit/<mood_name>")
def mood_edit_page(mood_name):
    return render_template("mood_edit.html", mood=mood_name)


# ----------------------------------------------------------------------
# API: Mood master list & stats
# ----------------------------------------------------------------------
@api_moods_bp.route("/api/mood_master_list")
def api_mood_master_list():
    moods = load_mood_list_file()
    return jsonify({"master_moods": moods})


@api_moods_bp.route("/api/mood_stats")
def api_mood_stats():
    stats = get_cached_mood_stats()
    if stats is None:
        return jsonify({"error": "No cached stats. Please refresh."}), 404
    return jsonify(stats)


@api_moods_bp.route("/api/refresh_mood_stats", methods=["POST"])
def api_refresh_mood_stats():
    background_executor.submit(refresh_mood_stats)
    return jsonify({"message": "Mood stats refresh started in background"}), 202


# ----------------------------------------------------------------------
# API: Mood management
# ----------------------------------------------------------------------
@api_moods_bp.route("/api/mood/add_to_list", methods=["POST"])
def api_mood_add_to_list():
    data = request.get_json()
    mood = data.get("mood")
    if not mood:
        return jsonify({"error": "Missing mood"}), 400
    mood = mood.strip()
    moods = load_mood_list_file()
    if mood.lower() not in [m.lower() for m in moods]:
        moods.append(mood)
        write_mood_list_file(moods)
        background_executor.submit(refresh_mood_stats)
        return jsonify({"message": "Added to master list"})
    else:
        return jsonify({"message": "Already in master list"})


@api_moods_bp.route("/api/mood/in_master/<mood_name>")
def api_mood_in_master(mood_name):
    moods = load_mood_list_file()
    in_master = any(m.lower() == mood_name.lower() for m in moods)
    return jsonify({"in_master": in_master})


@api_moods_bp.route("/api/mood/master_list/download")
def download_mood_master_list():
    if not os.path.exists(Config.MOOD_LIST_FILE):
        abort(404)
    return send_from_directory(
        os.path.dirname(Config.MOOD_LIST_FILE),
        os.path.basename(Config.MOOD_LIST_FILE),
        as_attachment=True,
        download_name="mood_list.txt",
    )


@api_moods_bp.route("/api/mood/<mood_name>")
def api_mood_info(mood_name):
    mood_lower = mood_name.lower()

    cached_stats = get_cached_mood_stats()
    if cached_stats and "mood_counts" in cached_stats:
        mood_counts = cached_stats["mood_counts"]
        for mood_key, count in mood_counts.items():
            if mood_key.lower() == mood_lower:
                if "cached_at" in cached_stats and is_cache_stale(cached_stats["cached_at"], max_age_hours=3):
                    background_executor.submit(refresh_mood_stats)
                return jsonify({"count": count})

    count = 0
    for filepath in tagger._collect_tags_from_path(Config.MUSIC_ROOT, recursive=True):
        tags = tagger.get_file_tags(filepath)
        if not tags or not tags.get("mood"):
            continue
        moods = [m.strip().lower() for m in tags["mood"].split(",")]
        if mood_lower in moods:
            count += 1

    background_executor.submit(refresh_mood_stats)
    return jsonify({"count": count})


@api_moods_bp.route("/api/mood/rename", methods=["POST"])
def api_rename_mood():
    data = request.get_json()
    old = data.get("old")
    new = data.get("new")
    if not old or not new:
        return jsonify({"error": "Missing parameters"}), 400
    old = old.strip()
    new = new.strip()
    if old.lower() == new.lower():
        return jsonify({"error": "New name must be different"}), 400

    def do_rename():
        files_updated, errors = tagger.batch_replace_mood(Config.MUSIC_ROOT, old, new)
        moods = load_mood_list_file()
        updated_moods = []
        for m in moods:
            if m.lower() == old.lower():
                updated_moods.append(new)
            else:
                updated_moods.append(m)
        write_mood_list_file(updated_moods)
        background_executor.submit(refresh_mood_stats)
        current_app.logger.info(
            f"Renamed mood '{old}' → '{new}': {files_updated} files updated, {len(errors)} errors"
        )
        if errors:
            current_app.logger.warning(f"Errors: {errors[:10]}")

    background_executor.submit(do_rename)
    return jsonify({"message": "Mood rename started in background"}), 202


@api_moods_bp.route("/api/mood/delete", methods=["POST"])
def api_delete_mood():
    data = request.get_json()
    mood = data.get("mood")
    if not mood:
        return jsonify({"error": "Missing mood"}), 400
    mood = mood.strip()

    def do_delete():
        files_updated, errors = tagger.batch_delete_mood(Config.MUSIC_ROOT, mood)
        moods = load_mood_list_file()
        updated_moods = [m for m in moods if m.lower() != mood.lower()]
        write_mood_list_file(updated_moods)
        background_executor.submit(refresh_mood_stats)
        current_app.logger.info(
            f"Deleted mood '{mood}': {files_updated} files updated, {len(errors)} errors"
        )
        if errors:
            current_app.logger.warning(f"Errors: {errors[:10]}")

    background_executor.submit(do_delete)
    return jsonify({"message": "Mood deletion started in background"}), 202


# ----------------------------------------------------------------------
# API: Mood analysis
# ----------------------------------------------------------------------
@api_moods_bp.route("/api/mood/analyze", methods=["POST"])
def api_mood_analyze():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400

    relative_path = data.get("path")
    if not relative_path:
        return jsonify({"error": "Path parameter is required. Format: {\"path\": \"artist/album/track.opus\"}"}), 400

    # Decode any HTML entities (e.g. &#39; → ') that may have come from Jinja2 auto-escaping
    relative_path = html.unescape(relative_path)

    task_data = {
        "path": relative_path,
        "type": "mood_analysis"
    }
    task_id = create_ai_task("mood_analysis", task_data)

    def do_analysis():
        try:
            update_ai_task(task_id, status="running")
            current_app.logger.info(f"Starting mood analysis task {task_id} for {relative_path}")

            result = ai_mood_analysis.analyze_single_track(relative_path)

            if "error" in result:
                update_ai_task(task_id, status="failed", error=result["error"])
                current_app.logger.error(f"Mood analysis task {task_id} failed: {result['error']}")
            else:
                update_ai_task(task_id, status="completed", result=result)
                current_app.logger.info(f"Mood analysis task {task_id} completed successfully")

        except Exception as e:
            error_msg = str(e)
            update_ai_task(task_id, status="failed", error=error_msg)
            current_app.logger.error(f"Mood analysis task {task_id} failed with exception: {e}")
            import traceback
            traceback.print_exc(file=sys.stderr)

    background_executor.submit(do_analysis)

    return jsonify({
        "success": True,
        "message": "Mood analysis started in background",
        "task_id": task_id,
        "status": "queued",
        "path": relative_path
    }), 202


@api_moods_bp.route("/api/mood/analyze/status/<task_id>", methods=["GET"])
def api_mood_analyze_status(task_id):
    task = get_ai_task(task_id)
    if not task:
        return jsonify({
            "success": False,
            "error": f"Task {task_id} not found"
        }), 404

    response = {
        "success": True,
        "task_id": task_id,
        "type": task["type"],
        "status": task["status"],
        "created_at": task["created_at"],
        "completed_at": task.get("completed_at"),
        "path": task.get("data", {}).get("path")
    }

    if task["status"] == "completed":
        response["result"] = task.get("result")
    elif task["status"] == "failed":
        response["error"] = task.get("error")

    return jsonify(response)
