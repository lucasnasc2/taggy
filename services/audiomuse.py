"""AudioMuse-AI API client — the mood data source for taggy.

GET /external/search?title=&artist=   -> candidates (item_id, title, author, album)
GET /external/get_score?id=<item_id>  -> tempo, key, scale, energy, mood_vector, other_features
Auth: Authorization: Bearer <API_TOKEN>
"""
import logging
import unicodedata

import requests
from config import Config

logger = logging.getLogger(__name__)


def is_configured():
    return bool(Config.AUDIOMUSE_URL and Config.AUDIOMUSE_API_TOKEN)


def _get(path, params=None):
    if not Config.AUDIOMUSE_URL:
        raise RuntimeError("AUDIOMUSE_URL is not configured")
    headers = {"Authorization": "Bearer " + Config.AUDIOMUSE_API_TOKEN} if Config.AUDIOMUSE_API_TOKEN else {}
    r = requests.get(Config.AUDIOMUSE_URL + path, params=params or {}, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()


def _clean(x):
    """Drop invisible/format characters (U+2060 WORD JOINER, ZWSP, ...), keep case/spacing."""
    if not x:
        return ""
    return "".join(ch for ch in x if unicodedata.category(ch) != "Cf")


def _norm(x):
    """Lowercase, accent-folded, whitespace-collapsed form used for comparisons."""
    x = unicodedata.normalize("NFKD", _clean(x))
    x = "".join(ch for ch in x if not unicodedata.combining(ch))
    return " ".join(x.split()).strip().lower()


def _flat(x):
    """_norm with spaces removed - survives tags like 'P o l v o s'."""
    return _norm(x).replace(" ", "")


def search_track(title, artist):
    params = {}
    t = _clean(title).strip()
    a = _clean(artist).strip()
    if t:
        params["title"] = t
    if a:
        params["artist"] = a
    if not params:
        return []
    res = _get("/external/search", params)
    if isinstance(res, list):
        return res
    return res.get("items") or res.get("results") or []


def _unified_search(text):
    try:
        res = _get("/external/search", {"search_query": _clean(text).strip()})
    except Exception:
        return []
    if isinstance(res, list):
        return res
    return res.get("items") or res.get("results") or []


def get_score(item_id):
    return _get("/external/get_score", {"id": item_id})


def match_and_score(title, artist, album=None):
    """Best AudioMuse match for a track -> score dict, or None."""
    t, tf = _norm(title), _flat(title)
    a, al = _norm(artist), _norm(album)

    def rank(c):
        r = 0
        if _norm(c.get("title")) == t or _flat(c.get("title")) == tf:
            r += 2
        if a and _norm(c.get("author")) == a:
            r += 2
        if al and _norm(c.get("album")) == al:
            r += 1
        return r

    for candidates in (
        search_track(title, artist),   # exact title + artist
        search_track(title, None),     # title only (AudioMuse filters on artist too)
        _unified_search(title),        # autocomplete query
    ):
        if not candidates:
            continue
        best = max(candidates, key=rank)
        if rank(best) >= 2:
            return get_score(best["item_id"])
    return None
