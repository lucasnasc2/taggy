import os
import json
import time
import logging
from pathlib import Path
from config import Config
from .ai_tools import get_ai_tools

# Setup module logger
logger = logging.getLogger(__name__)

# Supported audio extensions
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus"}

# Cache version for format changes
CACHE_VERSION = "2.0"


def load_cache_if_valid(cache_path, audio_path, lrc_path=None):
    """
    Load cached features if cache exists and is valid.
    Returns cached data dict or None if cache is invalid/missing.
    """
    try:
        if not cache_path.exists():
            logger.debug(f"Cache file does not exist: {cache_path}")
            return None

        # Read cache file
        with open(cache_path, "r", encoding="utf-8") as f:
            cache_data = json.load(f)

        # Validate cache version
        if cache_data.get("version") != CACHE_VERSION:
            logger.debug(
                f"Cache version mismatch: {cache_data.get('version')} != {CACHE_VERSION}"
            )
            return None

        # Validate audio file modification time
        audio_mtime = audio_path.stat().st_mtime
        if cache_data.get("audio_mtime") != audio_mtime:
            logger.debug(
                f"Audio file modified: cache={cache_data.get('audio_mtime')}, current={audio_mtime}"
            )
            return None

        # Validate LRC file modification time if applicable
        if lrc_path and lrc_path.exists():
            lrc_mtime = lrc_path.stat().st_mtime
            if cache_data.get("lrc_mtime") != lrc_mtime:
                logger.debug(
                    f"LRC file modified: cache={cache_data.get('lrc_mtime')}, current={lrc_mtime}"
                )
                return None
        elif cache_data.get("lrc_mtime") is not None:
            # Cache expects LRC but it doesn't exist now
            logger.debug(f"LRC file missing but cache expects it")
            return None

        # Note: FILTER_FOR_MOOD configuration removed - always filter for mood features

        logger.info(f"Cache valid: {cache_path}")
        return cache_data

    except Exception as e:
        logger.warning(f"Error loading cache {cache_path}: {e}")
        return None


def save_cache(
    cache_path, audio_path, lrc_path=None, filtered_features=None, lyrics_sample=""
):
    """
    Save filtered features and lyrics to cache file.
    """
    try:
        # Get modification times
        audio_mtime = audio_path.stat().st_mtime
        lrc_mtime = lrc_path.stat().st_mtime if lrc_path and lrc_path.exists() else None

        # Prepare cache data
        cache_data = {
            "version": CACHE_VERSION,
            "audio_mtime": audio_mtime,
            "lrc_mtime": lrc_mtime,
            "filtered_features": filtered_features,
            "lyrics_sample": lyrics_sample,
        }

        # Write cache file
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, indent=2)

        logger.info(f"Cache saved: {cache_path}")
        return True

    except Exception as e:
        logger.error(f"Error saving cache {cache_path}: {e}")
        return False


def parse_lrc_sample(lrc_path, max_lines=10):
    """Extract a plain text sample from an LRC file."""
    try:
        with open(lrc_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        logger.warning(f"Could not read LRC {lrc_path}: {e}")
        return ""

    lyrics_parts = []
    for line in lines[:max_lines]:
        line = line.strip()
        if not line:
            continue
        # Remove timestamps like [00:12.34]
        if line.startswith("[") and "]" in line:
            text = line.split("]", 1)[1].strip()
            if text:
                lyrics_parts.append(text)
        else:
            # Some LRC files have plain text lines
            lyrics_parts.append(line)
    return " ".join(lyrics_parts)


def fetch_audiomuse_features(audio_path):
    """Get mood features for one file from AudioMuse-AI (matched by title/artist tags)."""
    from .audiomuse import match_and_score
    from .tagger import get_file_tags

    tags = get_file_tags(str(audio_path)) or {}
    title = (tags.get("title") or "").strip()
    artist = (tags.get("artist") or "").strip()
    album = (tags.get("album") or "").strip()
    if not title:
        return {"error": "no title tag in file"}
    try:
        score = match_and_score(title, artist, album)
    except Exception as e:
        return {"error": "AudioMuse request failed: %s" % e}
    if not score:
        return {"error": "no AudioMuse match for %r / %r" % (title, artist)}

    def _vec(v):
        out = {}
        for part in (v or "").split(","):
            if ":" in part:
                k, val = part.rsplit(":", 1)
                try:
                    out[k.strip()] = float(val)
                except ValueError:
                    pass
        return out

    return {
        "title": score.get("title") or title,
        "author": score.get("author") or artist,
        "genre": tags.get("genre") or "",
        "tempo": score.get("tempo"),
        "key": score.get("key"),
        "scale": score.get("scale"),
        "energy": score.get("energy"),
        "duration": score.get("duration"),
        "year": score.get("year"),
        "mood_vector": _vec(score.get("mood_vector")),
        "other_features": _vec(score.get("other_features")),
    }


def analyze_mood_with_ai(mood_features, lyrics_sample):
    """
    Analyze mood using AI based on acoustic features and lyrics.
    Uses the GEMS (Geneva Emotional Music Scale) framework.
    Returns list of mood strings in lowercase.
    """
    try:
        ai_tools = get_ai_tools()
        if not ai_tools.is_available():
            raise RuntimeError("AI service not available")

        # ------------------------------------------------------------------
        # 1. PRE-PROCESS: Translate raw features into a musician's plain-English
        #    summary (no longer includes Russell valence/arousal scores).
        # ------------------------------------------------------------------
        def _translate_features(features_dict):
            try:
                tempo = float(features_dict.get("tempo") or 0)
                energy = features_dict.get("energy")
                key = features_dict.get("key") or "?"
                scale = features_dict.get("scale") or "unknown"
                duration = float(features_dict.get("duration") or 0)
                mood_vector = features_dict.get("mood_vector") or {}
                other = features_dict.get("other_features") or {}

                if tempo < 70:     tempo_desc = "Very slow (<70 BPM)"
                elif tempo < 90:   tempo_desc = "Slow (70-89 BPM)"
                elif tempo < 115:  tempo_desc = "Mid-tempo (90-114 BPM)"
                elif tempo < 140:  tempo_desc = "Fast (115-139 BPM)"
                elif tempo < 175:  tempo_desc = "Very fast (140-174 BPM)"
                else:              tempo_desc = "Extremely fast (175+ BPM)"

                styles = ", ".join(
                    "%s %.2f" % (k, v)
                    for k, v in sorted(mood_vector.items(), key=lambda kv: -kv[1])[:5]
                ) or "unknown"
                axes = ", ".join(
                    "%s %.2f" % (k, v)
                    for k, v in sorted(other.items(), key=lambda kv: -kv[1])
                ) or "unknown"
                energy_line = ("%.2f (0-1)" % energy) if isinstance(energy, (int, float)) else "unknown"
                dur_line = ("%d:%02d" % (int(duration // 60), int(duration % 60))) if duration else "unknown"

                summary = f"""
MUSICAL PROFILE (AudioMuse-AI sonic analysis):
ENERGY & RHYTHM
Tempo      : {tempo_desc} ({tempo:.0f} BPM)
Key/scale  : {key} {scale}
Energy     : {energy_line}   Duration: {dur_line}
STYLE PROFILE (top model labels)
{styles}
MOOD AXES (0-1, all axes present on every track)
{axes}
"""
                genre_hint = features_dict.get("genre") or "Unknown"
                title_hint = features_dict.get("title") or "Unknown"
                return summary, genre_hint, title_hint
            except Exception:
                logger.exception("Failed to build AudioMuse musical summary")
                return "Error generating musical summary.", "Unknown", "Unknown"
        musical_summary, genre_hint, title_hint = _translate_features(mood_features)

        # ------------------------------------------------------------------
        # 2. SYSTEM PROMPT — based on GEMS (Geneva Emotional Music Scale)
        # ------------------------------------------------------------------
        system_prompt = """You are a senior music curator tagging tracks for a streaming platform.
Your sole job: assign 4–7 lowercase mood tags to a track based on acoustic data and lyrics,
using the **GEMS (Geneva Emotional Music Scale)** framework.

OUTPUT FORMAT — respond with ONLY a valid JSON array. No markdown, no commentary.
Good: ["wonder", "power", "joyful-activation", "bass-heavy", "celebratory"]
Bad:  Here are the moods: ... / {"moods": [...]} / ```json [...]```

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THEORETICAL FRAMEWORK: GEMS-9 (Geneva Emotional Music Scale)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
GEMS defines 9 distinct emotional dimensions derived from how listeners
describe their felt experience while listening to music. These dimensions
are **independent** and can co‑occur in any combination (e.g., a track
can be high in both Power and Tenderness).

The GEMS‑9 factors and their associated adjectives:

1. WONDER
   amazed, dazzled, marveling, astonished, awestruck

2. TRANSCENDENCE
   inspired, spiritual, feeling of communion, ethereal, mystical

3. TENDERNESS
   mellow, soft, affectionate, gentle, warm, caring

4. NOSTALGIA
   sentimental, dreamy, melancholic but sweet, wistful, yearning

5. PEACEFULNESS
   serene, calm, relaxed, tranquil, soothing, placid

6. POWER
   triumphant, energetic, heroic, strong, mighty, forceful, driving

7. JOYFUL ACTIVATION
   dancing, bouncy, festive, celebratory, euphoric, exuberant, playful

8. SADNESS
   sorrowful, depressed, mournful, grieving, downhearted, blue

9. TENSION
   nervous, impatient, agitated, anxious, uneasy, restless

KEY ADVANTAGE FOR WORLD / LATIN / AFRICAN MUSIC:
GEMS does **not** force every emotion onto a valence‑arousal grid.
• Minor‑key Salsa / Cumbia / Timba often scores high on **Joyful Activation**
  and **Power** — the minor tonality creates rhythmic tension for dancing,
  not sadness.
• Complex drumming can be **Powerful** and **Transcendent** without being
  “happy” or “angry”.
• A track can be high in **Nostalgia**, **Tenderness**, and **Wonder**
  simultaneously — no quadrant conflict.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TAGGING RULES (APPLY IN ORDER)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

RULE 1 — IDENTIFY PRIMARY GEMS FACTORS (CULTURALLY AWARE)
────────────────────────────────────────────────────────
Based on the acoustic profile, genre hint, title hint, and lyrics (if any),
select **2–4 GEMS factors** that best capture the **intended emotional
experience** of a listener in the cultural context of this music.

IMPORTANT — DO NOT RELY ON SIMPLISTIC HEURISTICS:
• Fast tempo + minor key ≠ automatically Sad or Tense. In Salsa, Afrobeat,
  Flamenco, etc., fast minor‑key music is often **Joyful Activation + Power**.
• Dissonance and noise can be **Power** (aggressive) or **Tension** (uneasy)
  depending on genre conventions (e.g., Trap vs. Industrial).
• Slow tempo + major key ≠ automatically Peaceful. Could be **Nostalgia**
  or **Tenderness** or even **Sadness** (bittersweet).

Consider the **genre context**:
  Salsa / Cumbia / Afrobeat / Dancehall / Reggaeton:
     Prioritize Joyful Activation, Power, possibly Transcendence.
  Blues / Doom Metal / Dark Ambient:
     Prioritize Sadness, Nostalgia, Tension.
  Trap / Drill / Hardcore Rap:
     Prioritize Power, Tension, sometimes Sadness.
  Worship / Gospel / Devotional:
     Prioritize Transcendence, Wonder, Tenderness.
  Classical / Cinematic:
     All dimensions possible; rely on musical profile.

RULE 2 — SELECT SPECIFIC MOOD TAGS FROM THOSE FACTORS
─────────────────────────────────────────────────────
For each chosen GEMS factor, pick **1–2 concrete adjectives** from the
vocabulary list above (or very close synonyms). You may also use the
factor name itself (e.g., "wonder", "power") as a tag.

RULE 3 — LYRICS OVERRIDE (if lyrics present)
────────────────────────────────────────────
If lyrics clearly express an emotion that is **different from** the purely
musical impression, give extra weight to the lyrical theme when choosing
GEMS factors and tags.
Examples:
  Bravado / street life / flex    → Power, Tension, Joyful Activation
  Grief / loss / heartbreak       → Sadness, Nostalgia
  Romance / intimacy              → Tenderness, Peacefulness
  Euphoria / party / celebration  → Joyful Activation, Power, Wonder
  Spirituality / awe              → Transcendence, Wonder
  Anger / defiance                → Power, Tension

RULE 4 — MOOD-AXIS MODIFIERS (add 1-2 if strongly present)
──────────────────────────────────────────────────────────────────
These are **secondary** tags that describe the **sound texture** but
still relate to emotional impact. Use only when the axis is extreme.
  • aggressive > 0.65                → "gritty", "raw", "harsh"
  • danceable > 0.65 + party > 0.65  → "celebratory", "vibrant", "party"
  • relaxed > 0.65                   → "gentle", "soothing"
  • sad > 0.65                       → "melancholic", "bittersweet"
  • happy > 0.65                     → "uplifting", "bright"

RULE 5 — GENRE‑SPECIFIC FLAVOR (optional)
────────────────────────────────────────
If appropriate, add **one** genre‑aligned tag that reinforces the cultural
context (this is not a GEMS factor but helps downstream retrieval).
Examples:
  Trap / Hip‑Hop   → "trap", "street", "swagger"
  Salsa / Latin    → "celebratory", "vibrant", "rhythmic"
  Electronic       → "pulsing", "driving", "hypnotic"
  Rock / Metal     → "anthemic", "crushing", "raw"
  Ambient          → "atmospheric", "ethereal", "dreamy"

HARD CONSTRAINTS:
  ✗ Never: "fast", "slow", "good", "musical", "rhythmic", "nice" (not moods)
  ✗ Never more than 7 tags or fewer than 4
  ✗ Never describe production technique as a mood (e.g. "compressed", "loud")
  ✓ All tags lowercase, single words or hyphenated compounds
  ✓ Tags must describe how a LISTENER FEELS, not technical audio properties
  ✓ Final set should represent at least 2 distinct GEMS dimensions
"""

        # ------------------------------------------------------------------
        # 3. USER PROMPT — provides the musical profile and asks for GEMS‑based tags.
        # ------------------------------------------------------------------
        user_prompt = f"""Tag this track using the GEMS framework.

━━━ GENRE & TITLE CONTEXT ━━━
Genre hint: {genre_hint}
Title hint: {title_hint}

━━━ LYRICS SAMPLE (if any) ━━━
\"\"\"{lyrics_sample if lyrics_sample else 'Instrumental — no lyrics present'}\"\"\"

━━━ FULL MUSICAL PROFILE (acoustic features) ━━━
{musical_summary}

Return ONLY the JSON array of 4–7 lowercase mood tags (GEMS‑aligned)."""

        # ------------------------------------------------------------------
        # 4. CALL AI API
        # ------------------------------------------------------------------
        logger.info("Calling AI API for GEMS‑based mood analysis...")
        ai_response = ai_tools.call_ai_api(system_prompt, user_prompt, Config.DEEPSEEK_MODEL)

        # ------------------------------------------------------------------
        # 5. PARSE RESPONSE
        # ------------------------------------------------------------------
        moods = ai_tools.parse_json_array_response(ai_response)

        if not moods:
            raise ValueError("AI response did not contain valid mood descriptors")

        moods = [str(m).lower().strip() for m in moods if m]

        logger.info(f"AI mood analysis completed: {moods}")
        return moods

    except Exception as e:
        logger.error(f"AI mood analysis failed: {e}")
        raise


def analyze_single_track(relative_path):
    """
    Analyze a single audio file and return mood-relevant features.
    Returns dictionary with analysis results or error.
    """
    start_time = time.time()

    # Validate relative path
    if not relative_path:
        return {"error": "File path is required"}

    # Resolve to absolute path within music library
    music_root = Path(Config.MUSIC_ROOT)
    full_path = music_root / relative_path.lstrip("/")

    # Security check: ensure path is within music library
    try:
        full_path.resolve().relative_to(music_root.resolve())
    except ValueError:
        return {"error": f"File path must be within music library: {relative_path}"}

    # Check if file exists
    if not full_path.exists():
        return {"error": f"File not found: {relative_path}"}

    # Check file extension
    if full_path.suffix.lower() not in AUDIO_EXTENSIONS:
        return {
            "error": f"Unsupported audio format: {full_path.suffix}. Supported: {AUDIO_EXTENSIONS}"
        }

    logger.info(f"Analyzing track: {relative_path}")

    # Determine cache file path (same name as audio file with .json extension)
    cache_path = full_path.with_suffix(".json")
    lrc_path = full_path.with_suffix(".lrc")

    # Try to load cached features
    cached_data = load_cache_if_valid(cache_path, full_path, lrc_path)

    if cached_data:
        # Use cached features and lyrics
        features = cached_data["filtered_features"]
        lyrics_sample = cached_data["lyrics_sample"]
        logger.info(f"Using cached features from {cache_path}")
    else:
        # 1. Extract acoustic features using Essentia CLI
        features = fetch_audiomuse_features(full_path)

        # Check if analysis returned an error
        if isinstance(features, dict) and "error" in features:
            error_msg = f"Analysis failed for {relative_path}: {features.get('error')}"
            logger.error(error_msg)
            return {"error": error_msg, "file": relative_path}

        # 2. Add lyrics sample if LRC exists
        lyrics_sample = ""
        if lrc_path.exists():
            lyrics_sample = parse_lrc_sample(lrc_path)


        # Save to cache for future use
        save_cache(cache_path, full_path, lrc_path, features, lyrics_sample)

    # 4. Perform AI mood analysis (required)
    try:
        logger.info("Starting AI mood analysis...")
        ai_mood_analysis = analyze_mood_with_ai(features, lyrics_sample)
    except Exception as e:
        error_msg = f"AI mood analysis failed: {str(e)}"
        logger.error(error_msg)
        return {"error": error_msg, "file": relative_path}

    # 5. Build response
    analysis_time = time.time() - start_time

    response = {
        "file": relative_path,
        "mood_features": features,
        "analysis_time": round(analysis_time, 2),
        "lyrics_sample": lyrics_sample,
        "ai_mood_analysis": ai_mood_analysis,
    }

    logger.info(f"Analysis completed for {relative_path} in {analysis_time:.2f}s")
    logger.info(f"AI mood analysis result: {ai_mood_analysis}")
    return response


def preprocess_sonic_features():
    """
    Scan music library and generate sonic analysis JSON for all tracks.
    Runs after genre tagging/normalization as part of standard pipeline.
    Processes tracks sequentially (one at a time) and skips files where
    trackName.json already exists.
    """
    import logging
    from pathlib import Path

    # Use the same logger as tagging for web UI display
    tagger_logger = logging.getLogger("tagger")

    music_root = Path(Config.MUSIC_ROOT)
    processed_count = 0
    skipped_count = 0
    error_count = 0

    tagger_logger.info("[SONIC] Starting sonic feature preprocessing...")

    # Walk the music library recursively
    for audio_path in music_root.rglob("*"):
        if audio_path.is_file() and audio_path.suffix.lower() in AUDIO_EXTENSIONS:
            # Check if JSON analysis file already exists
            json_path = audio_path.with_suffix(".json")
            if json_path.exists():
                # tagger_logger.info(
                #     f"[SONIC] Skipped {audio_path.relative_to(music_root)} (already analyzed)"
                # )
                skipped_count += 1
                continue

            # Process this track
            try:
                tagger_logger.info(
                    f"[SONIC] Processing {audio_path.relative_to(music_root)}"
                )

                # 1. Extract acoustic features using Essentia CLI
                features = fetch_audiomuse_features(audio_path)

                # Check if analysis returned an error
                if isinstance(features, dict) and "error" in features:
                    error_msg = f"Essentia analysis failed: {features.get('error')}"
                    tagger_logger.error(
                        f"[SONIC] Error processing {audio_path.relative_to(music_root)}: {error_msg}"
                    )
                    error_count += 1
                    continue

                # 2. Add lyrics sample if LRC exists
                lrc_path = audio_path.with_suffix(".lrc")
                lyrics_sample = ""
                if lrc_path.exists():
                    lyrics_sample = parse_lrc_sample(lrc_path)


                # 4. Save to JSON file (simplified version without mtime validation)
                try:
                    # Prepare data structure
                    cache_data = {
                        "version": CACHE_VERSION,
                        "filtered_features": features,
                        "lyrics_sample": lyrics_sample,
                    }

                    # Write JSON file
                    with open(json_path, "w", encoding="utf-8") as f:
                        json.dump(cache_data, f, indent=2)

                    tagger_logger.info(
                        f"[SONIC] Processed {audio_path.relative_to(music_root)}"
                    )
                    processed_count += 1

                except Exception as e:
                    tagger_logger.error(
                        f"[SONIC] Error saving JSON for {audio_path.relative_to(music_root)}: {e}"
                    )
                    error_count += 1

            except Exception as e:
                tagger_logger.error(
                    f"[SONIC] Error processing {audio_path.relative_to(music_root)}: {e}"
                )
                error_count += 1

    # Log summary
    tagger_logger.info(
        f"[SONIC] Preprocessing complete: Processed {processed_count}, Skipped {skipped_count}, Errors {error_count}"
    )

    return {
        "processed": processed_count,
        "skipped": skipped_count,
        "errors": error_count,
    }
