"""
Genre & Canon API routes blueprint: everything under /api/genre*, /api/master_list,
/api/canon*, /api/normalize, genres pages, genre edit, canon management.
"""

import os
import sys
import json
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
from services import ai_genre_normalizer
from utils.helpers import unescape_path
from utils.logging_setup import tagger_logger
from services.background import background_executor
from services.tagging import (
    run_normalization_task,
    read_genre_list_file,
    write_genre_list_file,
    update_genre_list_file,
    remove_from_genre_list_file,
    load_normalization_rules,
    save_normalization_rules,
    create_ai_task,
    update_ai_task,
    get_ai_task,
)
from services.cache import (
    refresh_genre_stats,
    get_cached_stats,
    is_cache_stale,
)

api_genres_bp = Blueprint("api_genres", __name__)


# ----------------------------------------------------------------------
# Page routes
# ----------------------------------------------------------------------
@api_genres_bp.route("/genres")
def genres_page():
    return render_template("genres.html")


@api_genres_bp.route("/genres/search")
def search_genres_page():
    query = request.args.get("q", "")
    return render_template("genre_search.html", query=query)


@api_genres_bp.route("/genres/canon")
def genre_canon_page():
    return render_template("genre_canon.html")


@api_genres_bp.route("/genre/edit/<genre_name>")
def genre_edit(genre_name):
    return render_template("genre_edit.html", genre=genre_name)


# ----------------------------------------------------------------------
# API: Master list & Stats
# ----------------------------------------------------------------------
@api_genres_bp.route("/api/master_list")
def api_master_list():
    genres = read_genre_list_file()
    return jsonify({"master_genres": genres})


@api_genres_bp.route("/api/genre_stats")
def api_genre_stats():
    stats = get_cached_stats()
    if stats is None:
        return jsonify({"error": "No cached stats. Please refresh."}), 404
    return jsonify(stats)


@api_genres_bp.route("/api/genre/suggest")
def api_genre_suggest():
    q = request.args.get("q", "").strip().lower()
    if not q:
        return jsonify({"suggestions": []})
    genres = read_genre_list_file()
    matches = [g for g in genres if q in g.lower()]
    matches.sort()
    return jsonify({"suggestions": matches[:20]})


@api_genres_bp.route("/api/refresh_stats", methods=["POST"])
def api_refresh_stats():
    background_executor.submit(refresh_genre_stats)
    return jsonify({"message": "Stats refresh started in background"}), 202


# ----------------------------------------------------------------------
# API: Genre info & management
# ----------------------------------------------------------------------
@api_genres_bp.route("/api/genre/<genre_name>")
def api_genre_info(genre_name):
    genre_lower = genre_name.lower()

    cached_stats = get_cached_stats()
    if cached_stats and "genre_counts" in cached_stats:
        genre_counts = cached_stats["genre_counts"]
        for genre_key, count in genre_counts.items():
            if genre_key.lower() == genre_lower:
                if "cached_at" in cached_stats and is_cache_stale(cached_stats["cached_at"], max_age_hours=3):
                    background_executor.submit(refresh_genre_stats)
                return jsonify({"count": count})

    count = 0
    for filepath in tagger._collect_tags_from_path(Config.MUSIC_ROOT, recursive=True):
        tags = tagger.get_file_tags(filepath)
        if not tags or not tags.get("genre"):
            continue
        genres = [g.strip().lower() for g in tags["genre"].split(",")]
        if genre_lower in genres:
            count += 1

    background_executor.submit(refresh_genre_stats)
    return jsonify({"count": count})


@api_genres_bp.route("/api/genre/rename", methods=["POST"])
def api_rename_genre():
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
        files_updated, errors = tagger.batch_replace_genre(Config.MUSIC_ROOT, old, new)
        update_genre_list_file(old, new)
        background_executor.submit(refresh_genre_stats)
        current_app.logger.info(
            f"Renamed genre '{old}' → '{new}': {files_updated} files updated, {len(errors)} errors"
        )
        if errors:
            current_app.logger.warning(f"Errors: {errors[:10]}")

    background_executor.submit(do_rename)
    return jsonify({"message": "Genre rename started in background"}), 202


@api_genres_bp.route("/api/genre/delete", methods=["POST"])
def api_delete_genre():
    data = request.get_json()
    genre = data.get("genre")
    if not genre:
        return jsonify({"error": "Missing genre"}), 400
    genre = genre.strip()

    def do_delete():
        files_updated, errors = tagger.batch_delete_genre(Config.MUSIC_ROOT, genre)
        remove_from_genre_list_file(genre)
        background_executor.submit(refresh_genre_stats)
        current_app.logger.info(
            f"Deleted genre '{genre}': {files_updated} files updated, {len(errors)} errors"
        )
        if errors:
            current_app.logger.warning(f"Errors: {errors[:10]}")

    background_executor.submit(do_delete)
    return jsonify({"message": "Genre deletion started in background"}), 202


@api_genres_bp.route("/api/genre/add_to_list", methods=["POST"])
def api_add_to_list():
    data = request.get_json()
    genre = data.get("genre")
    if not genre:
        return jsonify({"error": "Missing genre"}), 400
    genre = genre.strip()
    genres = read_genre_list_file()
    if genre.lower() not in [g.lower() for g in genres]:
        genres.append(genre)
        write_genre_list_file(genres)
        background_executor.submit(refresh_genre_stats)
        return jsonify({"message": "Added to master list"})
    else:
        return jsonify({"message": "Already in master list"})


@api_genres_bp.route("/api/genre/in_master/<genre_name>")
def api_genre_in_master(genre_name):
    genres = read_genre_list_file()
    in_master = any(g.lower() == genre_name.lower() for g in genres)
    return jsonify({"in_master": in_master})


@api_genres_bp.route("/api/genre/master_list/download")
def download_master_list():
    if not os.path.exists(Config.GENRE_LIST_FILE):
        abort(404)
    return send_from_directory(
        os.path.dirname(Config.GENRE_LIST_FILE),
        os.path.basename(Config.GENRE_LIST_FILE),
        as_attachment=True,
        download_name="genre_list.txt",
    )


# ----------------------------------------------------------------------
# API: Canon rules (CRUD)
# ----------------------------------------------------------------------
@api_genres_bp.route("/api/canon/rules", methods=["GET"])
def api_get_canon_rules():
    rules_file = Config.NORMALIZATION_RULES_FILE
    if not os.path.exists(rules_file):
        return jsonify([])
    try:
        with open(rules_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return jsonify(data.get("rules", []))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@api_genres_bp.route("/api/canon/rules", methods=["POST"])
def api_add_canon_rule():
    data = request.get_json()
    canon = data.get("canon", "").strip()
    variants = data.get("variants", [])
    if not canon or not variants:
        return jsonify({"error": "Canon and at least one variant required"}), 400
    rules_file = Config.NORMALIZATION_RULES_FILE
    rules = []
    if os.path.exists(rules_file):
        with open(rules_file, "r", encoding="utf-8") as f:
            rules = json.load(f).get("rules", [])
    new_rule = {"canon": canon, "variants": variants}
    rules.append(new_rule)
    tagger.save_normalization_rules(rules_file, rules)
    return jsonify({"message": "Rule added", "rule": new_rule})


@api_genres_bp.route("/api/canon/rules", methods=["PUT"])
def api_update_canon_rule():
    data = request.get_json()
    index = data.get("index")
    canon = data.get("canon", "").strip()
    variants = data.get("variants", [])

    if index is None:
        return jsonify({"error": "Missing index"}), 400
    if not canon or not variants:
        return jsonify({"error": "Canon and at least one variant required"}), 400

    rules_file = Config.NORMALIZATION_RULES_FILE
    if not os.path.exists(rules_file):
        return jsonify({"error": "No rules file"}), 404

    with open(rules_file, "r", encoding="utf-8") as f:
        rules_data = json.load(f)
        rules = rules_data.get("rules", [])

    if index < 0 or index >= len(rules):
        return jsonify({"error": "Invalid index"}), 400

    for i, rule in enumerate(rules):
        if i == index:
            continue
        for variant in variants:
            if variant in rule["variants"]:
                return jsonify({
                    "error": f"Variant '{variant}' already maps to '{rule['canon']}'",
                    "conflict": {
                        "variant": variant,
                        "existing_canon": rule["canon"]
                    }
                }), 409

    old_rule = rules[index]
    rules[index] = {"canon": canon, "variants": variants}
    tagger.save_normalization_rules(rules_file, rules)

    return jsonify({
        "message": f"Rule updated from '{old_rule['canon']}' to '{canon}'",
        "rule": rules[index]
    })


@api_genres_bp.route("/api/canon/rules", methods=["DELETE"])
def api_delete_canon_rule():
    data = request.get_json()
    index = data.get("index")
    if index is None:
        return jsonify({"error": "Missing index"}), 400
    rules_file = Config.NORMALIZATION_RULES_FILE
    if not os.path.exists(rules_file):
        return jsonify({"error": "No rules file"}), 404
    with open(rules_file, "r", encoding="utf-8") as f:
        rules = json.load(f).get("rules", [])
    if index < 0 or index >= len(rules):
        return jsonify({"error": "Invalid index"}), 400
    deleted = rules.pop(index)
    tagger.save_normalization_rules(rules_file, rules)
    return jsonify({"message": f"Rule for '{deleted['canon']}' deleted"})


# ----------------------------------------------------------------------
# API: AI rule generation & preview
# ----------------------------------------------------------------------
@api_genres_bp.route("/api/canon/ai_generate", methods=["POST"])
def api_ai_generate_rules():
    data = request.get_json() or {}
    exclude_existing = data.get("exclude_existing", False)

    ai_normalizer = ai_genre_normalizer.get_ai_normalizer()
    if not ai_normalizer.is_available():
        return jsonify({
            "success": False,
            "error": "AI service not available. Check DEEPSEEK_API_KEY configuration."
        }), 503

    master_genres = read_genre_list_file()
    if not master_genres:
        return jsonify({
            "success": False,
            "error": "Master genre list is empty"
        }), 400

    existing_rules = []
    rules_file = Config.NORMALIZATION_RULES_FILE
    if os.path.exists(rules_file):
        try:
            with open(rules_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                existing_rules = data.get("rules", [])
        except Exception:
            existing_rules = []

    def do_ai_generation():
        try:
            current_app.logger.info(f"Starting AI rule generation with {len(master_genres)} genres")

            result = ai_normalizer.generate_rules(
                genres=master_genres,
                exclude_existing=exclude_existing,
                existing_rules=existing_rules
            )

            if not result["success"]:
                current_app.logger.error(f"AI generation failed: {result.get('error')}")
                return

            valid_rules = result.get("valid_rules", [])
            conflicts = result.get("conflicts", [])
            stats = result.get("stats", {})

            current_app.logger.info(f"AI generated {len(valid_rules)} valid rules with {len(conflicts)} conflicts")

            if valid_rules:
                integrated_rules = ai_normalizer.integrate_with_existing(
                    valid_rules, existing_rules
                )
                tagger.save_normalization_rules(rules_file, integrated_rules)
                current_app.logger.info(f"Saved {len(integrated_rules)} total rules to {rules_file}")

                if conflicts:
                    current_app.logger.warning(f"AI generation had {len(conflicts)} conflicts:")
                    for conflict in conflicts[:5]:
                        current_app.logger.warning(f"  Conflict for '{conflict['canon']}': {conflict['conflicts']}")

            background_executor.submit(refresh_genre_stats)

        except Exception as e:
            current_app.logger.error(f"AI rule generation task failed: {e}")
            import traceback
            traceback.print_exc(file=sys.stderr)

    background_executor.submit(do_ai_generation)

    return jsonify({
        "success": True,
        "message": "AI rule generation started in background",
        "genres_count": len(master_genres),
        "exclude_existing": exclude_existing
    }), 202


@api_genres_bp.route("/api/canon/ai_preview", methods=["POST"])
def api_ai_preview_rules():
    data = request.get_json() or {}
    exclude_existing = data.get("exclude_existing", False)

    ai_normalizer = ai_genre_normalizer.get_ai_normalizer()
    if not ai_normalizer.is_available():
        return jsonify({
            "success": False,
            "error": "AI service not available. Check DEEPSEEK_API_KEY configuration."
        }), 503

    master_genres = read_genre_list_file()
    if not master_genres:
        return jsonify({
            "success": False,
            "error": "Master genre list is empty"
        }), 400

    existing_rules = []
    rules_file = Config.NORMALIZATION_RULES_FILE
    if os.path.exists(rules_file):
        try:
            with open(rules_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                existing_rules = data.get("rules", [])
        except Exception:
            existing_rules = []

    task_data = {
        "exclude_existing": exclude_existing,
        "genres_count": len(master_genres),
        "existing_rules_count": len(existing_rules)
    }
    task_id = create_ai_task("preview", task_data)

    def do_ai_preview():
        try:
            update_ai_task(task_id, status="running")
            current_app.logger.info(f"Starting AI preview task {task_id} with {len(master_genres)} genres")

            result = ai_normalizer.generate_rules(
                genres=master_genres,
                exclude_existing=exclude_existing,
                existing_rules=existing_rules
            )

            if not result["success"]:
                error_msg = result.get("error", "AI generation failed")
                update_ai_task(task_id, status="failed", error=error_msg)
                current_app.logger.error(f"AI preview task {task_id} failed: {error_msg}")
                return

            preview_result = {
                "success": True,
                "preview": True,
                "raw_rules": result.get("raw_rules", []),
                "valid_rules": result.get("valid_rules", []),
                "conflicts": result.get("conflicts", []),
                "stats": result.get("stats", {}),
                "existing_rules_count": len(existing_rules),
                "would_add_count": len(result.get("valid_rules", []))
            }

            update_ai_task(task_id, status="completed", result=preview_result)
            current_app.logger.info(f"AI preview task {task_id} completed successfully")

        except Exception as e:
            error_msg = str(e)
            update_ai_task(task_id, status="failed", error=error_msg)
            current_app.logger.error(f"AI preview task {task_id} failed with exception: {e}")
            import traceback
            traceback.print_exc(file=sys.stderr)

    background_executor.submit(do_ai_preview)

    return jsonify({
        "success": True,
        "message": "AI preview started in background",
        "task_id": task_id,
        "status": "queued",
        "genres_count": len(master_genres),
        "exclude_existing": exclude_existing
    }), 202


@api_genres_bp.route("/api/canon/ai_task/<task_id>", methods=["GET"])
def api_ai_task_status(task_id):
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
        "data": task.get("data", {})
    }

    if task["status"] == "completed":
        response["result"] = task.get("result")
    elif task["status"] == "failed":
        response["error"] = task.get("error")

    return jsonify(response)


@api_genres_bp.route("/api/canon/ai_status", methods=["GET"])
def api_ai_status():
    ai_normalizer = ai_genre_normalizer.get_ai_normalizer()

    return jsonify({
        "available": ai_normalizer.is_available(),
        "enabled": Config.AI_RULE_GENERATION_ENABLED,
        "has_api_key": bool(Config.DEEPSEEK_API_KEY),
        "model": Config.DEEPSEEK_MODEL,
        "base_url": Config.DEEPSEEK_BASE_URL,
        "max_requests_per_day": Config.MAX_AI_REQUESTS_PER_DAY
    })


@api_genres_bp.route("/api/canon/save_custom_rules", methods=["POST"])
def api_save_custom_rules():
    try:
        data = request.get_json()
        if not data:
            return jsonify({"success": False, "error": "No data provided"}), 400

        rules = data.get("rules", [])
        mode = data.get("mode", "merge")

        if not rules:
            return jsonify({"success": False, "error": "No rules provided"}), 400

        existing_rules = load_normalization_rules()

        if mode == "replace":
            new_rules = rules
        else:
            ai_normalizer = ai_genre_normalizer.get_ai_normalizer()
            validation = ai_normalizer.validate_rules(rules, existing_rules)
            new_rules = ai_normalizer.integrate_with_existing(
                validation["valid_rules"], existing_rules
            )
            if validation["conflicts"]:
                current_app.logger.info(f"Found {len(validation['conflicts'])} conflicts when merging custom rules")

        save_normalization_rules(new_rules)
        current_app.logger.info(f"Saved {len(new_rules)} rules (mode: {mode})")

        return jsonify({
            "success": True,
            "message": f"Rules {mode}ed successfully",
            "rules_count": len(new_rules)
        })

    except Exception as e:
        current_app.logger.error(f"Error saving custom rules: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@api_genres_bp.route("/api/canon/normalize", methods=["POST"])
def api_normalize_genres():
    background_executor.submit(run_normalization_task)
    return jsonify({"message": "Genre normalization started in background"}), 202
