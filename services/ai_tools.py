#!/usr/bin/env python3
"""
Shared AI tools for DeepSeek API integration.
Extracted from ai_genre_normalizer.py and extended for suggestion generation.
"""

import os
import json
import logging
import time
from typing import List, Dict, Any, Optional, Tuple
import openai
from config import Config

logger = logging.getLogger(__name__)


class AITools:
    """Shared AI service for DeepSeek API integration."""
    
    def __init__(self):
        self.client_initialized = False
        self._init_client()
        self.request_count = 0
        self.last_request_time = 0
        self.RATE_LIMIT_SECONDS = 2  # Be nice to the API
        
    def _init_client(self):
        """Initialize OpenAI/DeepSeek client using older API style."""
        if not Config.DEEPSEEK_API_KEY:
            logger.warning("DEEPSEEK_API_KEY not set. AI services disabled.")
            return
            
        try:
            # Configure OpenAI/DeepSeek using the older API style
            openai.api_key = Config.DEEPSEEK_API_KEY
            openai.api_base = Config.DEEPSEEK_BASE_URL
            
            # Test the configuration
            self.client_initialized = True
            logger.info(f"AI client initialized with model: {Config.DEEPSEEK_MODEL}")
            
        except Exception as e:
            logger.error(f"Failed to initialize AI client: {e}")
            self.client_initialized = False
    
    def _rate_limit(self):
        """Simple rate limiting."""
        now = time.time()
        elapsed = now - self.last_request_time
        if elapsed < self.RATE_LIMIT_SECONDS:
            time.sleep(self.RATE_LIMIT_SECONDS - elapsed)
        self.last_request_time = time.time()
        self.request_count += 1
    
    def is_available(self) -> bool:
        """Check if AI service is available."""
        return (self.client_initialized and 
                Config.AI_RULE_GENERATION_ENABLED and
                bool(Config.DEEPSEEK_API_KEY))
    
    def call_ai_api(self, system_prompt: str, user_prompt: str, model: str = None) -> Optional[str]:
        """Call DeepSeek API with prompts using older OpenAI API."""
        if not self.is_available():
            raise RuntimeError("AI service not available")
        
        self._rate_limit()
        
        try:
            # Use specified model or default to chat model for backward compatibility
            model_to_use = model or Config.DEEPSEEK_MODEL
            logger.info(f"Calling AI API with model: {model_to_use}")
            
            # Use older OpenAI API style
            response = openai.ChatCompletion.create(
                model=model_to_use,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.3,  # Low temperature for consistency
                max_tokens=2000,  # Enough for genre suggestions
                request_timeout=60
            )
            
            content = response.choices[0].message.content
            logger.info(f"AI response received, length: {len(content)} chars")
            
            # Log response snippet for debugging
            if len(content) > 500:
                logger.debug(f"Response snippet (first 500 chars): {content[:500]}...")
            else:
                logger.debug(f"Full response: {content}")
            
            # Save full response to debug file if debug mode enabled
            if Config.DEBUG_MODE:
                debug_dir = os.path.join(Config.DATA_DIR, "debug")
                os.makedirs(debug_dir, exist_ok=True)
                debug_file = os.path.join(debug_dir, f"ai_suggestion_{int(time.time())}.txt")
                with open(debug_file, "w", encoding="utf-8") as f:
                    f.write(f"Time: {time.ctime()}\n")
                    f.write(f"Length: {len(content)} chars\n")
                    f.write("-" * 80 + "\n")
                    f.write(content)
                logger.info(f"Full AI response saved to: {debug_file}")
            
            return content
            
        except Exception as e:
            logger.error(f"AI API call failed: {e}")
            raise
    
    def parse_json_array_response(self, response_text: str) -> List[str]:
        """Parse AI response that should be a JSON array of strings."""
        try:
            # Clean and extract JSON from response
            json_str = self._extract_and_clean_json(response_text)
            
            # Parse JSON
            data = json.loads(json_str)
            
            # Handle case where response is wrapped in a JSON object
            if isinstance(data, dict):
                # Look for common keys
                for key in ["suggestions", "genres", "result", "data"]:
                    if key in data and isinstance(data[key], list):
                        data = data[key]
                        break
            
            if not isinstance(data, list):
                logger.warning(f"Expected list but got {type(data)}, attempting to extract...")
                # Try to extract as comma-separated list
                if isinstance(data, str):
                    data = [item.strip() for item in data.split(",") if item.strip()]
                else:
                    data = []
            
            # Ensure all items are strings and limit to 5
            suggestions = []
            for item in data:
                if isinstance(item, str) and item.strip():
                    suggestions.append(item.strip())
                elif isinstance(item, (int, float)):
                    suggestions.append(str(item))
                if len(suggestions) >= 5:  # Max 5 suggestions
                    break
            
            logger.info(f"Parsed {len(suggestions)} suggestions from AI response")
            return suggestions
            
        except Exception as e:
            logger.error(f"Failed to parse AI response: {e}")
            # Try to extract suggestions from plain text
            return self._extract_suggestions_from_text(response_text)
    
    def _extract_and_clean_json(self, response_text: str) -> str:
        """Extract and clean JSON from AI response."""
        import re
        
        # Remove ALL invisible/control characters from start
        response_text = response_text.lstrip('\x00\x01\x02\x03\x04\x05\x06\x07\x08\x0b\x0c\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f')
        
        # Remove leading/trailing whitespace and BOM
        response_text = response_text.strip()
        if response_text.startswith('\ufeff'):  # UTF-8 BOM
            response_text = response_text[1:]
            logger.debug("Removed UTF-8 BOM")
        
        # Try to extract JSON from markdown code blocks
        json_match = re.search(r'```(?:json)?\s*(.*?)\s*```', response_text, re.DOTALL)
        if json_match:
            json_str = json_match.group(1).strip()
            logger.debug("Extracted JSON from markdown code block")
        else:
            # Look for JSON array pattern
            json_match = re.search(r'\[\s*".*?"\s*\]', response_text, re.DOTALL)
            if json_match:
                json_str = json_match.group(0)
                logger.debug("Extracted JSON using array pattern")
            else:
                # Try to parse entire response as JSON
                json_str = response_text
                logger.debug("Using entire response as JSON")
        
        # Clean common JSON issues
        json_str = self._fix_json_issues(json_str)
        
        return json_str
    
    def _fix_json_issues(self, json_str: str) -> str:
        """Fix common JSON formatting issues."""
        import re
        
        # Remove any non-JSON text before or after
        json_str = json_str.strip()
        
        # Fix trailing commas in arrays
        json_str = re.sub(r',\s*\]', ']', json_str)
        
        # Fix empty arrays with trailing commas: [,] -> []
        json_str = re.sub(r'\[\s*,\s*\]', '[]', json_str)
        
        # Fix unescaped quotes inside strings
        def fix_unescaped_quotes_in_string(match):
            content = match.group(1)
            # Process content to escape unescaped quotes
            result = []
            j = 0
            while j < len(content):
                if content[j] == '\\' and j + 1 < len(content) and content[j + 1] == '"':
                    # Already escaped quote, keep as is
                    result.append('\\"')
                    j += 2
                elif content[j] == '"':
                    # Unescaped quote, escape it
                    result.append('\\"')
                    j += 1
                else:
                    result.append(content[j])
                    j += 1
            return f'"{ "".join(result) }"'
        
        # Match strings that might have unescaped quotes
        json_str = re.sub(r'"((?:[^"\\]|\\.)*)"', fix_unescaped_quotes_in_string, json_str)
        
        return json_str
    
    def _extract_suggestions_from_text(self, text: str) -> List[str]:
        """Extract genre suggestions from plain text response."""
        import re
        
        suggestions = []
        
        # Look for numbered lists: 1. genre, 2. genre, etc.
        numbered_pattern = r'\d+\.\s*([^\n]+)'
        numbered_matches = re.findall(numbered_pattern, text)
        if numbered_matches:
            suggestions.extend([m.strip() for m in numbered_matches])
        
        # Look for bullet lists: - genre, * genre, etc.
        bullet_pattern = r'[-*•]\s*([^\n]+)'
        bullet_matches = re.findall(bullet_pattern, text)
        if bullet_matches:
            suggestions.extend([m.strip() for m in bullet_matches])
        
        # Look for quoted items: "genre", 'genre'
        quoted_pattern = r'["\']([^"\']+)["\']'
        quoted_matches = re.findall(quoted_pattern, text)
        if quoted_matches:
            suggestions.extend([m.strip() for m in quoted_matches])
        
        # Remove duplicates while preserving order
        seen = set()
        unique_suggestions = []
        for s in suggestions:
            if s.lower() not in seen:
                seen.add(s.lower())
                unique_suggestions.append(s)
        
        # Limit to 5
        unique_suggestions = unique_suggestions[:5]
        
        if unique_suggestions:
            logger.info(f"Extracted {len(unique_suggestions)} suggestions from plain text")
        
        return unique_suggestions


# Singleton instance
_ai_tools = None

def get_ai_tools() -> AITools:
    """Get singleton instance of AI tools."""
    global _ai_tools
    if _ai_tools is None:
        _ai_tools = AITools()
    return _ai_tools