"""
Navidrome Subsonic API service.

Consolidates all Navidrome API interaction: authentication, artist info,
now playing, cover art proxy, album cover lookup, and play redirect.
"""

import hashlib
import secrets
import requests
import logging
from config import Config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def get_navidrome_auth_params():
    """Generate authentication parameters for Navidrome Subsonic API."""
    salt = secrets.token_hex(16)
    token = hashlib.md5((Config.NAVIDROME_PASSWORD + salt).encode()).hexdigest()
    return {
        "u": Config.NAVIDROME_USERNAME,
        "t": token,
        "s": salt,
        "v": "1.16.1",
        "c": "taggy",
        "f": "json",
    }


# ---------------------------------------------------------------------------
# Artist info
# ---------------------------------------------------------------------------

def get_artist_info(artist_name):
    """
    Fetch artist information from Navidrome.

    Returns:
        dict: Artist info with photo_url, albumCount, songCount, playCount
              or None if artist not found or error.
    """
    if not Config.NAVIDROME_URL or not Config.NAVIDROME_USERNAME or not Config.NAVIDROME_PASSWORD:
        logger.warning("Navidrome credentials not configured")
        return None

    try:
        # First, search for the artist to get artist ID
        params = get_navidrome_auth_params()
        params["query"] = artist_name
        params["artistCount"] = 10

        resp = requests.get(
            f"{Config.NAVIDROME_URL.rstrip('/')}/rest/search3",
            params=params,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

        if "subsonic-response" not in data or data["subsonic-response"]["status"] != "ok":
            logger.error(f"Navidrome API error: {data.get('subsonic-response', {}).get('error', {})}")
            return None

        # Look for matching artist in search results
        search_result = data["subsonic-response"].get("searchResult3", {})
        artists = search_result.get("artist", [])

        if not artists:
            logger.info(f"Artist '{artist_name}' not found in Navidrome")
            return None

        # Find best match (case-insensitive)
        artist_match = None
        for artist in artists:
            if artist.get("name", "").lower() == artist_name.lower():
                artist_match = artist
                break

        if not artist_match:
            # Use first result if no exact match
            artist_match = artists[0]

        artist_id = artist_match.get("id")
        if not artist_id:
            logger.error(f"No artist ID found for '{artist_name}'")
            return None

        # Get detailed artist info
        params = get_navidrome_auth_params()
        params["id"] = artist_id

        resp = requests.get(
            f"{Config.NAVIDROME_URL.rstrip('/')}/rest/getArtistInfo2",
            params=params,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

        if "subsonic-response" not in data or data["subsonic-response"]["status"] != "ok":
            logger.error(f"Navidrome getArtistInfo2 error")
            return None

        artist_info = data["subsonic-response"].get("artistInfo2", {})

        # Build result
        result = {
            "id": artist_id,
            "name": artist_match.get("name", artist_name),
            "albumCount": artist_match.get("albumCount", 0),
            "songCount": artist_match.get("songCount", 0),
            "playCount": artist_info.get("playCount", 0),
            "photo_url": None,
        }

        # Get artist photo if available
        if artist_info.get("largeImageUrl"):
            result["photo_url"] = artist_info["largeImageUrl"]
        elif artist_info.get("mediumImageUrl"):
            result["photo_url"] = artist_info["mediumImageUrl"]
        elif artist_info.get("smallImageUrl"):
            result["photo_url"] = artist_info["smallImageUrl"]

        # If no photo URL, generate cover art URL
        if not result["photo_url"]:
            result["photo_url"] = (
                f"{Config.NAVIDROME_URL.rstrip('/')}/rest/getCoverArt"
                f"?id=ar-{artist_id}&size=300"
            )

        logger.info(
            f"Found artist info for '{artist_name}': {result['albumCount']} albums, "
            f"{result['songCount']} tracks"
        )
        return result

    except requests.exceptions.RequestException as e:
        logger.error(f"Navidrome API request failed: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error fetching artist info: {e}")
        return None


def get_artist_photo_url(artist_id, size=300):
    """Generate cover art URL for artist."""
    if not Config.NAVIDROME_URL:
        return None
    return f"{Config.NAVIDROME_URL.rstrip('/')}/rest/getCoverArt?id=ar-{artist_id}&size={size}"


def get_artist_initials(artist_name):
    """Get first 2 letters of artist name for fallback display."""
    if not artist_name:
        return "??"

    # Remove common prefixes and get first 2 letters
    name = artist_name.strip()
    if name.lower().startswith("the "):
        name = name[4:]

    if len(name) >= 2:
        return name[:2].upper()
    elif len(name) == 1:
        return name[0].upper() + "?"
    else:
        return "??"


# ---------------------------------------------------------------------------
# Now playing
# ---------------------------------------------------------------------------

def get_now_playing():
    """Fetch currently playing tracks from Navidrome's Subsonic API."""
    params = get_navidrome_auth_params()
    try:
        resp = requests.get(
            f"{Config.NAVIDROME_URL}/rest/getNowPlaying", params=params, timeout=5
        )
        resp.raise_for_status()
        data = resp.json()
        if "subsonic-response" in data and data["subsonic-response"]["status"] == "ok":
            return data["subsonic-response"].get("nowPlaying", {}).get("entry", [])
        else:
            logger.error(f"Subsonic error: {data}")
            return []
    except Exception as e:
        logger.error(f"Failed to fetch now playing: {e}")
        return []


# ---------------------------------------------------------------------------
# Cover art
# ---------------------------------------------------------------------------

def get_cover_art(cover_id, size=120):
    """
    Proxy cover art from Navidrome.

    Returns (bytes, content_type) or raises requests.RequestException.
    """
    salt = secrets.token_hex(16)
    token = hashlib.md5((Config.NAVIDROME_PASSWORD + salt).encode()).hexdigest()
    params = {
        "u": Config.NAVIDROME_USERNAME,
        "t": token,
        "s": salt,
        "v": "1.16.1",
        "c": "flask-admin",
        "id": cover_id,
        "size": size,
    }
    resp = requests.get(
        f"{Config.NAVIDROME_URL}/rest/getCoverArt", params=params, timeout=5
    )
    resp.raise_for_status()
    return resp.content, resp.headers.get("Content-Type", "image/jpeg")


def search_album_cover(artist, album):
    """
    Search for an album in Navidrome and return its coverArt id.

    Returns cover_id string or None if not found.
    """
    album_for_search = album
    if len(album) > 7 and album[4:7] == " - " and album[:4].isdigit():
        album_for_search = album[7:]

    params = get_navidrome_auth_params()
    params["query"] = f"{artist} {album_for_search}"

    resp = requests.get(
        f"{Config.NAVIDROME_URL}/rest/search2", params=params, timeout=10
    )
    resp.raise_for_status()
    data = resp.json()

    if "subsonic-response" not in data or data["subsonic-response"]["status"] != "ok":
        return None

    songs = data["subsonic-response"].get("searchResult2", {}).get("song", [])
    if not songs:
        return None

    return songs[0].get("coverArt")


# ---------------------------------------------------------------------------
# Play redirect
# ---------------------------------------------------------------------------

def search_song(artist, album, title):
    """
    Search for a specific song in Navidrome.

    Returns dict with albumId and track number, or None if not found.
    """
    params = get_navidrome_auth_params()
    params["query"] = f"{artist} {album} {title}"

    resp = requests.get(
        f"{Config.NAVIDROME_URL}/rest/search2", params=params, timeout=10
    )
    resp.raise_for_status()
    data = resp.json()

    if "subsonic-response" not in data or data["subsonic-response"]["status"] != "ok":
        return None

    songs = data["subsonic-response"].get("searchResult2", {}).get("song", [])
    if not songs:
        return None

    song = songs[0]
    album_id = song.get("albumId")
    track_number = song.get("track", 1)
    if not album_id:
        return None

    return {"album_id": album_id, "track": track_number}
