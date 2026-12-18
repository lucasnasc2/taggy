"""
AI Suggestions API routes blueprint: /api/suggestions*, AI status endpoints.
"""

import os
import json
from flask import (
    Blueprint,
    request,
    jsonify,
    current_app,
)
from config import Config
from services import ai_suggestion_engine
from utils.helpers import unescape_path
from services.background import background_executor
from services.tagging import run_ai_suggestion_task

api_suggestions_bp = Blueprint("api_suggestions", __name__)


@api_suggestions_bp.route("/api/suggestions/album/<artist_name>/<album_name>", methods=["GET"])
def api_get_album_suggestions(artist_name, album_name):
    artist_name = unescape_path(artist_name)
    album_name = unescape_path(album_name)

    try:
        suggestion_engine = ai_suggestion_engine.get_ai_suggestion_engine()

        if not suggestion_engine.ai_tools.is_available():
            return jsonify({
                "success": False,
                "error": "AI service not available",
                "suggestions": []
            }), 503

        suggestions = suggestion_engine.get_suggestions_for_album(artist_name, album_name)

        return jsonify({
            "success": True,
            "artist": artist_name,
            "album": album_name,
            "suggestions": suggestions,
            "count": len(suggestions)
        })

    except Exception as e:
        current_app.logger.error(f"Failed to get suggestions for {artist_name} - {album_name}: {e}")
        return jsonify({
            "success": False,
            "error": str(e),
            "suggestions": []
        }), 500


@api_suggestions_bp.route("/api/suggestions/cache", methods=["GET"])
def api_get_suggestions_cache():
    artist = request.args.get("artist")
    album = request.args.get("album")

    try:
        suggestion_engine = ai_suggestion_engine.get_ai_suggestion_engine()
        cache_data = suggestion_engine.get_cached_suggestions(artist, album)

        return jsonify({
            "success": True,
            "cache": cache_data
        })

    except Exception as e:
        current_app.logger.error(f"Failed to get suggestions cache: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@api_suggestions_bp.route("/api/suggestions/generate", methods=["POST"])
def api_generate_suggestions():
    try:
        background_executor.submit(run_ai_suggestion_task)

        return jsonify({
            "success": True,
            "message": "AI suggestion generation started in background"
        }), 202

    except Exception as e:
        current_app.logger.error(f"Failed to start suggestion generation: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@api_suggestions_bp.route("/api/suggestions/clear_cache", methods=["POST"])
def api_clear_suggestions_cache():
    try:
        suggestion_engine = ai_suggestion_engine.get_ai_suggestion_engine()
        suggestion_engine.clear_cache()

        return jsonify({
            "success": True,
            "message": "Suggestions cache cleared"
        })

    except Exception as e:
        current_app.logger.error(f"Failed to clear suggestions cache: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@api_suggestions_bp.route("/api/suggestions/status", methods=["GET"])
def api_suggestions_status():
    try:
        suggestion_engine = ai_suggestion_engine.get_ai_suggestion_engine()

        cache_file = os.path.join(Config.DATA_DIR, "ai_suggestions_cache.json")
        cache_exists = os.path.exists(cache_file)

        if cache_exists:
            with open(cache_file, "r", encoding="utf-8") as f:
                cache_data = json.load(f)
                cache_stats = cache_data.get("stats", {})
        else:
            cache_stats = {}

        return jsonify({
            "success": True,
            "ai_available": suggestion_engine.ai_tools.is_available(),
            "cache_exists": cache_exists,
            "cache_stats": cache_stats,
            "config": {
                "enable_ai_suggestions_after_tagging": Config.ENABLE_AI_SUGGESTIONS_AFTER_TAGGING,
                "ai_rule_generation_enabled": Config.AI_RULE_GENERATION_ENABLED,
                "has_api_key": bool(Config.DEEPSEEK_API_KEY)
            }
        })

    except Exception as e:
        current_app.logger.error(f"Failed to get suggestions status: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500
