#!/usr/bin/env python3
"""
AI-powered genre suggestion engine.
Generates culturally adapted genre suggestions for untagged albums using DeepSeek.
"""

import os
import json
import logging
import time
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime, timezone
from config import Config
from . import ai_tools

logger = logging.getLogger(__name__)


class AIGenreSuggestionEngine:
    """AI service for generating genre suggestions for albums."""
    
    def __init__(self):
        self.ai_tools = ai_tools.get_ai_tools()
        self.cache_file = os.path.join(Config.DATA_DIR, "ai_suggestions_cache.json")
        self._ensure_cache_file()
        
    def _ensure_cache_file(self):
        """Ensure cache file exists with proper structure."""
        if not os.path.exists(self.cache_file):
            cache_data = {
                "version": "1.0",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "suggestions": {},
                "stats": {
                    "total_albums": 0,
                    "total_suggestions": 0,
                    "last_updated": None
                }
            }
            self._save_cache(cache_data)
            logger.info(f"Created new suggestions cache file: {self.cache_file}")
    
    def _load_cache(self) -> Dict[str, Any]:
        """Load suggestions cache from file."""
        try:
            with open(self.cache_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Failed to load suggestions cache: {e}")
            # Return empty cache structure
            return {
                "version": "1.0",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "suggestions": {},
                "stats": {
                    "total_albums": 0,
                    "total_suggestions": 0,
                    "last_updated": None
                }
            }
    
    def _save_cache(self, cache_data: Dict[str, Any]):
        """Save suggestions cache to file."""
        try:
            # Ensure directory exists
            os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)
            
            # Update stats
            suggestions = cache_data.get("suggestions", {})
            total_suggestions = sum(len(sugs) for sugs in suggestions.values())
            
            cache_data["stats"] = {
                "total_albums": len(suggestions),
                "total_suggestions": total_suggestions,
                "last_updated": datetime.now(timezone.utc).isoformat()
            }
            
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump(cache_data, f, indent=2, ensure_ascii=False)
            
            logger.debug(f"Saved suggestions cache with {len(suggestions)} albums, {total_suggestions} suggestions")
            
        except Exception as e:
            logger.error(f"Failed to save suggestions cache: {e}")
            raise
    
    def build_suggestion_prompt(self, artist: str, album: str) -> Tuple[str, str]:
        """
        Build system and user prompts for genre suggestions.
        
        Args:
            artist: Artist name
            album: Album name
            
        Returns:
            Tuple of (system_prompt, user_prompt)
        """
        system_prompt = """You are a music genre expert. Your task is to suggest up to 5 genres for music albums.

CRITICAL REQUIREMENTS:
1. You MUST return ONLY a valid JSON array of strings, no other text, no markdown, no explanations
2. The JSON must be properly formatted: ["genre1", "genre2", "genre3"]
3. Maximum 5 suggestions, minimum 1 suggestion
4. Do NOT include newlines inside string values
5. Validate your JSON before returning - it must parse correctly with json.loads()

SUGGESTION GUIDELINES:
1. Suggest genres that are most appropriate for the artist and album
2. If the artist is from a specific country, include country-adapted versions of genres
   Examples:
   - Rock artist from Brazil → ["rock", "Brazilian rock", "rock brasileiro"]
   - Cumbia artist from Argentina → ["cumbia", "cumbia argentina", "cumbia villera"]
   - Pop artist from Japan → ["pop", "J-pop", "Japanese pop"]
3. Include both general genres and specific subgenres when relevant
4. Prioritize the most common/recognizable genres first
5. Do NOT include mood descriptors (like "happy", "sad") - only musical genres
6. Do NOT include decade descriptors (like "80s rock") - just the genre

EXAMPLES OF GOOD SUGGESTIONS:
- For "Legião Urbana - Dois": ["rock", "Brazilian rock", "MPB", "alternative rock", "post-punk"]
- For "Buena Vista Social Club - Buena Vista Social Club": ["son cubano", "Cuban music", "bolero", "guajira", "traditional Cuban"]
- For "Radiohead - OK Computer": ["alternative rock", "art rock", "experimental rock", "electronic", "progressive rock"]

IMPORTANT: Before returning, validate that your JSON:
1. Is a valid array that starts with `[` and ends with `]`
2. Contains only strings (no numbers, booleans, or objects)
3. Has proper escaping for quotes
4. Parses correctly with JSON.parse()
5. Has between 1 and 5 items"""

        user_prompt = f"""Please suggest up to 5 music genres for this album:

Artist: {artist}
Album: {album}

Consider the artist's likely country of origin and include culturally adapted genre suggestions when appropriate.
Return ONLY a JSON array of genre strings, no other text."""

        return system_prompt, user_prompt
    
    def get_suggestions_for_album(self, artist: str, album: str, use_cache: bool = True) -> List[str]:
        """
        Get genre suggestions for a specific album.
        
        Args:
            artist: Artist name
            album: Album name
            use_cache: Whether to use cached suggestions if available
            
        Returns:
            List of genre suggestions (max 5)
        """
        cache_key = f"{artist.lower()}|{album.lower()}"
        
        # Check cache first
        if use_cache:
            cache_data = self._load_cache()
            cached = cache_data.get("suggestions", {}).get(cache_key)
            if cached:
                logger.debug(f"Found cached suggestions for {artist} - {album}")
                return cached.get("suggestions", [])
        
        # Generate new suggestions
        if not self.ai_tools.is_available():
            logger.warning("AI service not available, returning empty suggestions")
            return []
        
        try:
            system_prompt, user_prompt = self.build_suggestion_prompt(artist, album)
            
            logger.info(f"Generating AI suggestions for {artist} - {album}")
            response_text = self.ai_tools.call_ai_api(system_prompt, user_prompt)
            
            suggestions = self.ai_tools.parse_json_array_response(response_text)
            
            # Limit to 5 and ensure uniqueness
            unique_suggestions = []
            seen = set()
            for s in suggestions:
                if s.lower() not in seen:
                    seen.add(s.lower())
                    unique_suggestions.append(s)
                if len(unique_suggestions) >= 5:
                    break
            
            # Cache the results
            if unique_suggestions:
                self._cache_suggestions(artist, album, unique_suggestions)
                logger.info(f"Generated {len(unique_suggestions)} suggestions for {artist} - {album}")
            else:
                logger.warning(f"No suggestions generated for {artist} - {album}")
            
            return unique_suggestions
            
        except Exception as e:
            logger.error(f"Failed to generate suggestions for {artist} - {album}: {e}")
            return []
    
    def _cache_suggestions(self, artist: str, album: str, suggestions: List[str]):
        """Cache suggestions for an album."""
        cache_key = f"{artist.lower()}|{album.lower()}"
        
        cache_data = self._load_cache()
        
        cache_data["suggestions"][cache_key] = {
            "artist": artist,
            "album": album,
            "suggestions": suggestions,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": "ai"
        }
        
        self._save_cache(cache_data)
    
    def batch_generate_for_albums(self, albums: List[Dict[str, str]], max_per_batch: int = 10) -> Dict[str, Any]:
        """
        Generate suggestions for multiple albums in batches.
        
        Args:
            albums: List of dicts with 'artist' and 'album' keys
            max_per_batch: Maximum albums to process in one batch
            
        Returns:
            Dictionary with results
        """
        if not self.ai_tools.is_available():
            return {
                "success": False,
                "error": "AI service not available",
                "processed": 0,
                "generated": 0
            }
        
        total_albums = len(albums)
        processed = 0
        generated = 0
        
        logger.info(f"Starting batch suggestion generation for {total_albums} albums")
        
        # Process in batches to avoid overwhelming the API
        for i in range(0, total_albums, max_per_batch):
            batch = albums[i:i + max_per_batch]
            logger.info(f"Processing batch {i//max_per_batch + 1}: {len(batch)} albums")
            
            for album_info in batch:
                artist = album_info.get("artist", "")
                album = album_info.get("album", "")
                
                if not artist or not album:
                    logger.warning(f"Skipping album with missing info: {album_info}")
                    continue
                
                # Check cache first
                cache_key = f"{artist.lower()}|{album.lower()}"
                cache_data = self._load_cache()
                cached = cache_data.get("suggestions", {}).get(cache_key)
                
                if cached:
                    logger.debug(f"Skipping {artist} - {album} (already cached)")
                    processed += 1
                    continue
                
                # Generate suggestions
                suggestions = self.get_suggestions_for_album(artist, album, use_cache=False)
                
                if suggestions:
                    generated += 1
                
                processed += 1
                
                # Small delay between albums to be nice to the API
                time.sleep(1)
            
            # Longer delay between batches
            if i + max_per_batch < total_albums:
                logger.info(f"Batch complete, pausing before next batch...")
                time.sleep(5)
        
        logger.info(f"Batch generation complete: {processed} processed, {generated} new suggestions generated")
        
        return {
            "success": True,
            "processed": processed,
            "generated": generated,
            "total_albums": total_albums
        }
    
    def get_cached_suggestions(self, artist: str = None, album: str = None) -> Dict[str, Any]:
        """
        Get cached suggestions, optionally filtered by artist/album.
        
        Args:
            artist: Optional artist filter
            album: Optional album filter
            
        Returns:
            Dictionary with cached suggestions
        """
        cache_data = self._load_cache()
        
        if artist is None and album is None:
            return cache_data
        
        # Filter by artist and/or album
        filtered = {}
        suggestions = cache_data.get("suggestions", {})
        
        for key, data in suggestions.items():
            match_artist = (artist is None or data.get("artist", "").lower() == artist.lower())
            match_album = (album is None or data.get("album", "").lower() == album.lower())
            
            if match_artist and match_album:
                filtered[key] = data
        
        return {
            "version": cache_data.get("version", "1.0"),
            "suggestions": filtered,
            "stats": {
                "total_albums": len(filtered),
                "total_suggestions": sum(len(data.get("suggestions", [])) for data in filtered.values()),
                "last_updated": cache_data.get("stats", {}).get("last_updated")
            }
        }
    
    def clear_cache(self):
        """Clear all cached suggestions."""
        cache_data = {
            "version": "1.0",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "suggestions": {},
            "stats": {
                "total_albums": 0,
                "total_suggestions": 0,
                "last_updated": None
            }
        }
        self._save_cache(cache_data)
        logger.info("Cleared suggestions cache")


# Singleton instance
_ai_suggestion_engine = None

def get_ai_suggestion_engine() -> AIGenreSuggestionEngine:
    """Get singleton instance of AI suggestion engine."""
    global _ai_suggestion_engine
    if _ai_suggestion_engine is None:
        _ai_suggestion_engine = AIGenreSuggestionEngine()
    return _ai_suggestion_engine