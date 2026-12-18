#!/usr/bin/env python3
"""
AI-powered genre normalization rule generator.
Uses DeepSeek API to analyze master genre list and suggest normalization rules.
"""

import os
import json
import logging
import time
from typing import List, Dict, Any, Optional, Tuple
from config import Config
from . import ai_tools

logger = logging.getLogger(__name__)


class AIGenreNormalizer:
    """AI service for generating genre normalization rules."""
    
    def __init__(self):
        self.ai_tools = ai_tools.get_ai_tools()
    
    def is_available(self) -> bool:
        """Check if AI service is available."""
        return self.ai_tools.is_available()
    
    def build_prompt(self, genres: List[str], exclude_existing: bool = False, 
                    existing_rules: List[Dict] = None) -> Tuple[str, str]:
        """
        Build system and user prompts for the AI.
        
        Args:
            genres: List of genre strings
            exclude_existing: Whether to exclude genres already in rules
            existing_rules: List of existing normalization rules
            
        Returns:
            Tuple of (system_prompt, user_prompt)
        """
        # Filter genres if excluding existing
        if exclude_existing and existing_rules:
            existing_variants = set()
            for rule in existing_rules:
                existing_variants.add(rule.get("canon", "").lower())
                existing_variants.update([v.lower() for v in rule.get("variants", [])])
            
            filtered_genres = [
                g for g in genres 
                if g.lower() not in existing_variants
            ]
            logger.info(f"Filtered {len(genres) - len(filtered_genres)} genres already in rules")
            genres = filtered_genres
        
        if not genres:
            raise ValueError("No genres to analyze after filtering")
        
        # Format genre list for prompt
        genre_list_text = "\n".join([f"- {g}" for g in sorted(genres)])
        
        system_prompt = """You are a music genre normalization expert. Your task is to analyze a list of music genres and group together tags that represent the same musical genre.

CRITICAL JSON FORMATTING REQUIREMENTS:
1. You MUST return ONLY a valid JSON array, no other text, no markdown, no explanations
2. The JSON must be properly formatted with escaped quotes and newlines
3. If a genre name contains quotes, you MUST escape them: "genre with \"quotes\" inside"
4. Do NOT include newlines inside string values
5. Validate your JSON before returning - it must parse correctly with json.loads()
6. Format: [{"canon": "genre name", "variants": ["variant1", "variant2"]}]
7. The JSON array MUST be properly closed with a closing square bracket `]`

GROUPING RULES:
1. Group ONLY genres that are truly the same musical genre (e.g., "hip hop", "hip-hop", "hiphop")
2. Choose the most common/standard spelling as the canonical name
3. Include common misspellings, abbreviations, and variations
4. DO NOT group distinct genres (e.g., "rock" and "hard rock" should stay separate)
5. Consider subgenres carefully - only group if they're truly synonyms
6. Be conservative - better to under-group than over-group
7. Each variant must be different from the canon

FILTERING RULES:
1. ONLY include entries where you found actual variants (non-empty variants array)
2. If a canon genre has no variants, DO NOT include it in the output
3. The purpose is to create normalization rules, not just list genres

EXAMPLES OF GOOD GROUPINGS:
- "hip hop" (canon) with variants: ["hip-hop", "hiphop", "hip hop music"]
- "electronic" (canon) with variants: ["electronica", "electronic music"]
- "r&b" (canon) with variants: ["r and b", "r&b music", "rhythm and blues"]

EXAMPLES OF BAD GROUPINGS (DON'T DO THESE):
- "rock" and "hard rock" (these are different genres)
- "pop" and "k-pop" (k-pop is a subgenre, not a synonym)
- "jazz" and "jazz fusion" (fusion is a subgenre)
- {"canon": "acid jazz", "variants": []}  ← DON'T INCLUDE (empty variants)

IMPORTANT: Before returning, validate that your JSON:
1. Is a valid array that starts with `[` and ends with `]`
2. Has proper escaping for quotes
3. Has no newlines inside strings
4. Parses correctly with JSON.parse()
5. Contains ONLY entries with non-empty variants arrays"""

        user_prompt = f"""Here are {len(genres)} music genres from my library:

{genre_list_text}

Please analyze these genres and:
1. Identify groups of genres that represent the SAME musical genre
2. For each group, choose the best canonical name (most standard/common spelling)
3. List all variant spellings/forms that should map to this canonical name
4. Return as a JSON array of objects with "canon" and "variants" keys

Important: Be conservative. Only group genres that are truly synonyms, not just related.
Return ONLY the JSON array, no other text."""

        return system_prompt, user_prompt
    
    def call_ai_api(self, system_prompt: str, user_prompt: str) -> Optional[str]:
        """Call DeepSeek API with prompts using shared AI tools."""
        return self.ai_tools.call_ai_api(system_prompt, user_prompt)
    
    def parse_ai_response(self, response_text: str) -> List[Dict[str, Any]]:
        """Parse AI response into normalization rules with robust error handling."""
        try:
            # Clean and extract JSON from response
            json_str = self._extract_and_clean_json(response_text)
            
            # Parse JSON with detailed error logging and truncation repair
            data = self._parse_json_with_error_context(json_str, response_text)
            
            # Handle case where response is wrapped in a JSON object
            if isinstance(data, dict):
                # Look for common keys
                for key in ["rules", "normalization_rules", "groups", "result"]:
                    if key in data and isinstance(data[key], list):
                        data = data[key]
                        break
            
            if not isinstance(data, list):
                # If we got something other than a list, try to extract rules differently
                logger.warning(f"Expected list but got {type(data)}, attempting to extract rules...")
                data = self._extract_rules_from_any(data)
            
            # Validate each rule
            validated_rules = []
            for rule in data:
                if not isinstance(rule, dict):
                    continue
                    
                canon = rule.get("canon", "").strip()
                variants = rule.get("variants", [])
                
                if not canon:
                    continue
                
                # Ensure variants is a list
                if isinstance(variants, str):
                    variants = [v.strip() for v in variants.split(",") if v.strip()]
                elif isinstance(variants, list):
                    variants = [v.strip() for v in variants if v.strip()]
                else:
                    continue
                
                # Remove canon from variants if present
                variants = [v for v in variants if v.lower() != canon.lower()]
                
                # Only accept rules with non-empty variants (AI should filter these out, but double-check)
                if variants:  # Only include if there are actual variants
                    validated_rules.append({
                        "canon": canon,
                        "variants": variants,
                        "ai_generated": True,
                        "generated_at": time.time()
                    })
                else:
                    logger.debug(f"Skipping rule with empty variants: {canon}")
            
            logger.info(f"Parsed {len(validated_rules)} valid rules from AI response (filtered out empty variants)")
            return validated_rules
            
        except Exception as e:
            logger.error(f"Failed to parse AI response: {e}")
            # Log more context about the error
            self._log_json_error_context(e, response_text)
            # Return empty list instead of raising to allow UI to continue
            return []
    
    def _extract_rules_from_any(self, data: Any) -> List[Dict]:
        """Extract rules from various data structures."""
        if isinstance(data, list):
            return data
        elif isinstance(data, dict):
            # Try to find rules in common keys
            for key in ["rules", "normalization_rules", "groups", "result", "data"]:
                if key in data and isinstance(data[key], list):
                    return data[key]
            
            # If dict has canon/variants structure, wrap in list
            if "canon" in data or "variants" in data:
                return [data]
        
        # Return empty list as fallback
        return []
    
    def _extract_and_clean_json(self, response_text: str) -> str:
        """Extract and clean JSON from AI response."""
        import re
        
        # Log byte-level debugging for invisible characters
        self._log_response_bytes(response_text)
        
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
            json_match = re.search(r'\[\s*\{.*\}\s*\]', response_text, re.DOTALL)
            if json_match:
                json_str = json_match.group(0)
                logger.debug("Extracted JSON using array pattern")
            else:
                # Try to parse entire response as JSON
                json_str = response_text
                logger.debug("Using entire response as JSON")
        
        # Clean common JSON issues
        json_str = self._fix_json_issues(json_str)
        
        # Validate bracket matching before returning
        if not self._validate_json_structure(json_str):
            logger.warning("JSON structure validation failed, attempting to fix...")
            json_str = self._repair_json_structure(json_str)
        
        # Final validation: ensure it starts with [ and ends with ]
        json_str = json_str.strip()
        if not json_str.startswith('['):
            # Try to find the start of the array
            start_idx = json_str.find('[')
            if start_idx != -1:
                json_str = json_str[start_idx:]
                logger.debug(f"Trimmed text before array start at position {start_idx}")
            else:
                # If no array start found, wrap in array
                json_str = '[' + json_str + ']'
                logger.debug("Wrapped JSON in array brackets")
        
        if not json_str.endswith(']'):
            # Try to find the end of the array
            end_idx = json_str.rfind(']')
            if end_idx != -1:
                json_str = json_str[:end_idx + 1]
                logger.debug(f"Trimmed text after array end at position {end_idx}")
            else:
                # If no array end found, add closing bracket
                json_str = json_str + ']'
                logger.debug("Added closing array bracket")
        
        return json_str
    
    def _log_response_bytes(self, response_text: str):
        """Log first 50 bytes of response in hex and ASCII for debugging."""
        if not response_text:
            return
        
        first_bytes = response_text[:50].encode('utf-8')
        hex_str = ' '.join(f'{b:02x}' for b in first_bytes)
        ascii_str = ''.join(chr(b) if 32 <= b < 127 else '.' for b in first_bytes)
        logger.debug(f"First 50 bytes (hex): {hex_str}")
        logger.debug(f"First 50 bytes (ASCII): {ascii_str}")
    
    def _fix_json_issues(self, json_str: str) -> str:
        """Fix common JSON formatting issues with robust state machine."""
        import re
        
        # Remove any non-JSON text before or after
        json_str = json_str.strip()
        
        # Fix trailing commas in arrays and objects (common AI mistake)
        # Remove commas before ] or }
        json_str = re.sub(r',\s*([}\]])', r'\1', json_str)
        
        # Fix empty arrays with trailing commas: [,] -> []
        json_str = re.sub(r'\[\s*,\s*\]', '[]', json_str)
        
        # Fix empty objects with trailing commas: {,} -> {}
        json_str = re.sub(r'\{\s*,\s*\}', '{}', json_str)
        
        # Process the entire JSON string as a single unit (not line by line)
        # This preserves string continuity across newlines
        result_chars = []
        in_string = False
        escaped = False
        i = 0
        
        while i < len(json_str):
            char = json_str[i]
            
            if char == '\\' and not escaped:
                escaped = True
                result_chars.append(char)
                i += 1
                continue
            elif char == '"' and not escaped:
                in_string = not in_string
                result_chars.append(char)
                i += 1
                escaped = False
                continue
            elif char == '\n' and in_string and not escaped:
                # Replace newline inside string with escaped newline
                result_chars.append('\\n')
                i += 1
                escaped = False
                continue
            elif char == '\r' and in_string and not escaped:
                # Replace carriage return inside string with escaped newline
                result_chars.append('\\n')
                i += 1
                escaped = False
                continue
            else:
                result_chars.append(char)
                i += 1
                escaped = False
        
        json_str = ''.join(result_chars)
        
        # Fix unescaped quotes inside strings using a more robust approach
        # We need to be careful not to break already escaped quotes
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
        # Look for quote, then any characters (including escaped quotes), then quote
        json_str = re.sub(r'"((?:[^"\\]|\\.)*)"', fix_unescaped_quotes_in_string, json_str)
        
        # Fix common AI formatting issues
        # Remove spaces before colons in objects
        json_str = re.sub(r'\s*:\s*', ':', json_str)
        # Ensure proper spacing after commas
        json_str = re.sub(r',\s*', ',', json_str)
        # Add missing commas between array elements
        json_str = re.sub(r'}\s*{', '},{', json_str)
        json_str = re.sub(r']\s*\[', '],[', json_str)
        
        return json_str
    
    def _validate_json_structure(self, json_str: str) -> bool:
        """Simple bracket matching validation."""
        stack = []
        in_string = False
        escaped = False
        
        for char in json_str:
            if char == '\\' and not escaped:
                escaped = True
                continue
            elif char == '"' and not escaped:
                in_string = not in_string
            elif not in_string:
                if char in '[{':
                    stack.append(char)
                elif char in ']}':
                    if not stack:
                        return False
                    opening = stack.pop()
                    if (opening == '[' and char != ']') or (opening == '{' and char != '}'):
                        return False
            escaped = False
        
        return len(stack) == 0
    
    def _repair_json_structure(self, json_str: str) -> str:
        """Attempt to repair JSON structure by fixing bracket mismatches."""
        import re
        
        # Count brackets
        open_brackets = json_str.count('[') + json_str.count('{')
        close_brackets = json_str.count(']') + json_str.count('}')
        
        # If missing closing brackets, add them
        if open_brackets > close_brackets:
            missing = open_brackets - close_brackets
            # Try to determine which brackets are missing
            last_open = None
            for i, char in enumerate(reversed(json_str)):
                if char in '[{':
                    last_open = char
                    break
            
            if last_open == '[':
                json_str += ']' * missing
            elif last_open == '{':
                json_str += '}' * missing
            else:
                json_str += ']' * missing  # Default to array
        
        # If missing opening brackets, try to fix
        elif close_brackets > open_brackets:
            # Remove extra closing brackets from the end
            extra = close_brackets - open_brackets
            while extra > 0 and json_str and json_str[-1] in ']}':
                json_str = json_str[:-1]
                extra -= 1
        
        return json_str
    
    def _parse_json_with_error_context(self, json_str: str, original_response: str) -> Any:
        """Parse JSON with detailed error context logging and truncation repair."""
        try:
            return json.loads(json_str)
        except json.JSONDecodeError as e:
            # Check if error is near the end (truncated response)
            if self._is_truncated_error(e, json_str):
                logger.warning(f"JSON appears truncated at position {e.pos}/{len(json_str)}. Attempting repair...")
                repaired_json = self._repair_truncated_json(json_str, e)
                try:
                    return json.loads(repaired_json)
                except json.JSONDecodeError as e2:
                    logger.warning(f"Repaired JSON still invalid, trying partial parse...")
                    # Try to parse as much as possible
                    return self._parse_partial_json(json_str, e)
            
            # Log detailed error context
            self._log_json_decode_error(e, json_str, original_response)
            raise
    
    def _is_truncated_error(self, error: json.JSONDecodeError, json_str: str) -> bool:
        """Check if JSON error appears to be due to truncation."""
        # Error near end of string (last 50 characters)
        if error.pos > len(json_str) - 50:
            return True
        
        # Unterminated string error near end
        if "Unterminated string" in str(error.msg) and error.pos > len(json_str) - 100:
            return True
        
        # Check if ending looks truncated
        last_100 = json_str[-100:] if len(json_str) >= 100 else json_str
        if '{"canon' in last_100 and not last_100.strip().endswith(']'):
            return True
        
        return False
    
    def _repair_truncated_json(self, json_str: str, error: json.JSONDecodeError) -> str:
        """Attempt to repair truncated JSON with better pattern detection."""
        logger.debug(f"Attempting to repair truncated JSON at position {error.pos}")
        
        # Log the problematic ending for debugging
        last_200 = json_str[-200:] if len(json_str) >= 200 else json_str
        logger.debug(f"Last 200 chars before repair: {last_200}")
        
        # Common truncation patterns
        repaired = json_str
        
        # Pattern 1: Ends with {"canon (missing closing quote and rest)
        if repaired.rstrip().endswith('{"canon'):
            # Remove the incomplete object
            repaired = repaired[:repaired.rfind('{"canon')]
            logger.debug("Removed incomplete object starting with {\"canon")
        
        # Pattern 2: Ends with {"canon}} (double closing braces)
        if repaired.rstrip().endswith('{"canon}}'):
            # Remove the malformed ending
            repaired = repaired[:repaired.rfind('{"canon}}')]
            logger.debug("Removed malformed {\"canon}} ending")
        
        # Pattern 3: Unterminated string at end
        if "Unterminated string" in str(error.msg):
            # Find the opening quote
            quote_pos = repaired.rfind('"', 0, error.pos)
            if quote_pos != -1:
                # Close the string and object
                # First, try to close the string properly
                repaired = repaired[:error.pos] + '"'
                # Then check if we need to close the object and array
                # Count open vs close braces after the quote position
                remaining = repaired[quote_pos:]
                open_braces = remaining.count('{') + remaining.count('[')
                close_braces = remaining.count('}') + remaining.count(']')
                
                # Add missing closing braces
                for _ in range(open_braces - close_braces):
                    # Check what needs to be closed
                    if repaired.rstrip().endswith(','):
                        repaired = repaired.rstrip()[:-1]
                    if repaired.rstrip().endswith('{'):
                        repaired += '}'
                    elif repaired.rstrip().endswith('['):
                        repaired += ']'
                    else:
                        repaired += '}'
                logger.debug("Closed unterminated string and added missing brackets")
        
        # Pattern 4: Ends with incomplete object like {"canon": "genre", "variants": [
        if repaired.rstrip().endswith('"variants": ['):
            # Remove the incomplete array
            repaired = repaired[:repaired.rfind('"variants": [')]
            logger.debug("Removed incomplete variants array")
        
        # Pattern 5: Ends with incomplete array like ["variant1", "variant2
        if '"variants": [' in repaired and not repaired.rstrip().endswith(']'):
            # Find the last opening bracket for variants
            variants_start = repaired.rfind('"variants": [')
            if variants_start != -1:
                # Count quotes after the opening bracket to see if we have an incomplete string
                after_variants = repaired[variants_start + len('"variants": ['):]
                quote_count = after_variants.count('"')
                if quote_count % 2 == 1:  # Odd number of quotes means unterminated string
                    # Close the string and array
                    repaired = repaired.rstrip()
                    if not repaired.endswith('"'):
                        repaired += '"'
                    repaired += ']'
                    logger.debug("Closed unterminated variant string and array")
        
        # Ensure proper closing
        repaired = repaired.rstrip()
        
        # Remove trailing comma if present
        if repaired.endswith(','):
            repaired = repaired[:-1]
        
        # Ensure ends with closing array bracket
        if not repaired.endswith(']'):
            # Count brackets to see what's missing
            open_brackets = repaired.count('[') + repaired.count('{')
            close_brackets = repaired.count(']') + repaired.count('}')
            
            if open_brackets > close_brackets:
                missing = open_brackets - close_brackets
                # Add appropriate closing brackets based on context
                for _ in range(missing):
                    if repaired.rstrip().endswith(','):
                        repaired = repaired.rstrip()[:-1]
                    # Check last non-whitespace char to determine what to add
                    last_char = repaired.rstrip()[-1] if repaired.rstrip() else ''
                    if last_char == '{':
                        repaired += '}'
                    elif last_char == '[':
                        repaired += ']'
                    else:
                        # Default to closing the outermost array
                        repaired += ']'
                logger.debug(f"Added {missing} closing brackets")
        
        # Final cleanup: ensure ends with ]
        repaired = repaired.rstrip()
        if not repaired.endswith(']'):
            repaired += ']'
        
        # Validate the repaired JSON has balanced brackets
        open_count = repaired.count('[') + repaired.count('{')
        close_count = repaired.count(']') + repaired.count('}')
        if open_count != close_count:
            logger.warning(f"Repaired JSON still has unbalanced brackets: {open_count} open, {close_count} close")
        
        logger.debug(f"Repaired JSON length: {len(repaired)} (was {len(json_str)})")
        return repaired
    
    def _parse_partial_json(self, json_str: str, error: json.JSONDecodeError) -> Any:
        """Attempt to parse as much valid JSON as possible before error."""
        try:
            decoder = json.JSONDecoder()
            data, idx = decoder.raw_decode(json_str)
            logger.warning(f"Successfully parsed partial JSON up to position {idx}/{len(json_str)}")
            
            # Ensure we have a list
            if isinstance(data, dict):
                # Look for list in common keys
                for key in ["rules", "normalization_rules", "groups", "result"]:
                    if key in data and isinstance(data[key], list):
                        return data[key]
            
            if isinstance(data, list):
                return data
            else:
                return []
                
        except json.JSONDecodeError as e2:
            logger.error(f"Failed to parse even partial JSON: {e2}")
            # Try to extract valid JSON fragments using a more robust approach
            return self._extract_json_fragments(json_str)
    
    def _extract_json_fragments(self, json_str: str) -> List[Dict]:
        """Extract valid JSON fragments from malformed JSON string."""
        import re
        
        fragments = []
        
        # Look for complete rule objects: {"canon": "...", "variants": [...]}
        # This regex looks for objects that start with {"canon" and have variants array
        rule_pattern = r'\{\s*"canon"\s*:\s*"[^"]*"\s*,\s*"variants"\s*:\s*\[[^\]]*\]\s*\}'
        
        matches = re.finditer(rule_pattern, json_str, re.DOTALL)
        for match in matches:
            rule_text = match.group(0)
            try:
                # Clean up the rule text
                rule_text = rule_text.strip()
                # Fix common issues in the fragment
                rule_text = re.sub(r',\s*\]', ']', rule_text)  # Remove trailing comma before ]
                rule_text = re.sub(r',\s*\}', '}', rule_text)  # Remove trailing comma before }
                
                rule = json.loads(rule_text)
                if isinstance(rule, dict) and "canon" in rule:
                    # Ensure variants is a list
                    variants = rule.get("variants", [])
                    if isinstance(variants, str):
                        variants = [v.strip() for v in variants.split(",") if v.strip()]
                    elif not isinstance(variants, list):
                        variants = []
                    
                    # Remove canon from variants if present
                    canon = rule.get("canon", "").strip()
                    variants = [v.strip() for v in variants if v.strip().lower() != canon.lower()]
                    
                    fragments.append({
                        "canon": canon,
                        "variants": variants,
                        "ai_generated": True,
                        "generated_at": time.time(),
                        "extracted_from_fragment": True
                    })
                    logger.debug(f"Extracted valid rule fragment: {canon}")
            except json.JSONDecodeError as e:
                logger.debug(f"Failed to parse rule fragment: {e}")
                continue
        
        # If we found fragments, return them
        if fragments:
            logger.info(f"Extracted {len(fragments)} valid rule fragments from malformed JSON")
            return fragments
        
        # Fallback: Look for simpler patterns like {"canon": "genre name"}
        simple_pattern = r'\{\s*"canon"\s*:\s*"[^"]*"\s*(?:,\s*"variants"\s*:\s*\[[^\]]*\])?\s*\}'
        simple_matches = re.finditer(simple_pattern, json_str, re.DOTALL)
        
        for match in simple_matches:
            rule_text = match.group(0)
            try:
                # Try to parse as JSON
                rule = json.loads(rule_text)
                if isinstance(rule, dict) and "canon" in rule:
                    canon = rule.get("canon", "").strip()
                    variants = rule.get("variants", [])
                    if isinstance(variants, str):
                        variants = [v.strip() for v in variants.split(",") if v.strip()]
                    elif not isinstance(variants, list):
                        variants = []
                    
                    fragments.append({
                        "canon": canon,
                        "variants": variants,
                        "ai_generated": True,
                        "generated_at": time.time(),
                        "extracted_from_fragment": True
                    })
            except:
                continue
        
        if fragments:
            logger.info(f"Extracted {len(fragments)} simple rule fragments from malformed JSON")
        
        return fragments
    
    def _log_json_decode_error(self, error: json.JSONDecodeError, json_str: str, original_response: str):
        """Log detailed JSON decode error information."""
        error_pos = error.pos
        error_line = error.lineno
        error_col = error.colno
        
        logger.error(f"JSON decode error at position {error_pos} (line {error_line}, col {error_col}): {error.msg}")
        
        # Show context around the error
        context_start = max(0, error_pos - 100)
        context_end = min(len(json_str), error_pos + 100)
        error_context = json_str[context_start:context_end]
        
        # Calculate marker position within context
        marker_pos = min(100, error_pos - context_start)
        
        logger.error(f"Error context (100 chars before/after):")
        logger.error(f"...{error_context}...")
        logger.error(f"{' ' * (marker_pos + 3)}^")
        
        # Also log the original response snippet
        if len(original_response) > 1000:
            logger.error(f"Original response snippet (first 1000 chars): {original_response[:1000]}...")
        else:
            logger.error(f"Original response: {original_response}")
    
    def _log_json_error_context(self, error: Exception, response_text: str):
        """Log context for any JSON parsing error."""
        logger.error(f"JSON parsing error: {error}")
        
        # Log the problematic part of the response
        if hasattr(error, 'pos'):
            # JSONDecodeError has position info
            error_pos = error.pos
            context_start = max(0, error_pos - 200)
            context_end = min(len(response_text), error_pos + 200)
            error_context = response_text[context_start:context_end]
            
            logger.error(f"Error around position {error_pos}:")
            logger.error(f"...{error_context}...")
            
            # Mark the exact position
            marker_pos = min(200, error_pos - context_start)
            logger.error(f"{' ' * (marker_pos + 3)}^")
        else:
            # Generic error, log first 1000 chars
            logger.error(f"Response text (first 1000 chars): {response_text[:1000]}...")
        
        # Save full response to debug file if debug mode enabled
        if Config.DEBUG_MODE:
            debug_dir = os.path.join(Config.DATA_DIR, "debug")
            os.makedirs(debug_dir, exist_ok=True)
            debug_file = os.path.join(debug_dir, f"ai_response_error_{int(time.time())}.txt")
            with open(debug_file, "w", encoding="utf-8") as f:
                f.write(f"Error: {error}\n")
                f.write(f"Time: {time.ctime()}\n")
                f.write("-" * 80 + "\n")
                f.write(response_text)
            logger.info(f"Full error response saved to: {debug_file}")
    
    def validate_rules(self, rules: List[Dict], existing_rules: List[Dict] = None) -> Dict[str, Any]:
        """Validate AI-generated rules against existing rules."""
        if existing_rules is None:
            existing_rules = []
        
        # Build mapping of existing variants
        existing_variant_to_canon = {}
        for rule in existing_rules:
            canon = rule.get("canon", "").lower()
            for variant in rule.get("variants", []):
                existing_variant_to_canon[variant.lower()] = canon
        
        conflicts = []
        valid_rules = []
        
        for rule in rules:
            canon = rule.get("canon", "").lower()
            variants = [v.lower() for v in rule.get("variants", [])]
            
            rule_conflicts = []
            
            # Check for conflicts with existing rules
            for variant in variants:
                if variant in existing_variant_to_canon:
                    existing_canon = existing_variant_to_canon[variant]
                    if existing_canon != canon:
                        rule_conflicts.append({
                            "variant": variant,
                            "existing_canon": existing_canon,
                            "new_canon": canon
                        })
            
            # Check for duplicates within the rule
            seen = set()
            unique_variants = []
            for variant in rule.get("variants", []):
                v_lower = variant.lower()
                if v_lower not in seen and v_lower != canon:
                    seen.add(v_lower)
                    unique_variants.append(variant)
            
            if unique_variants:
                valid_rule = rule.copy()
                valid_rule["variants"] = unique_variants
                valid_rules.append(valid_rule)
            
            if rule_conflicts:
                conflicts.append({
                    "canon": rule.get("canon"),
                    "conflicts": rule_conflicts
                })
        
        return {
            "valid_rules": valid_rules,
            "conflicts": conflicts,
            "total_rules": len(rules),
            "valid_count": len(valid_rules),
            "conflict_count": len(conflicts)
        }
    
    def integrate_with_existing(self, new_rules: List[Dict], existing_rules: List[Dict]) -> List[Dict]:
        """Integrate new rules with existing rules, avoiding duplicates."""
        # Build mapping for quick lookup
        existing_map = {}
        for rule in existing_rules:
            canon = rule.get("canon", "").lower()
            variants = set(v.lower() for v in rule.get("variants", []))
            existing_map[canon] = {
                "rule": rule,
                "variants": variants
            }
        
        integrated = existing_rules.copy()
        
        for new_rule in new_rules:
            new_canon = new_rule.get("canon", "").lower()
            new_variants = [v.lower() for v in new_rule.get("variants", [])]
            
            if new_canon in existing_map:
                # Merge variants with existing rule
                existing_rule = existing_map[new_canon]["rule"]
                existing_variants = set(v.lower() for v in existing_rule.get("variants", []))
                
                # Add new variants not already present
                for variant in new_variants:
                    if variant not in existing_variants and variant != new_canon:
                        existing_rule["variants"].append(
                            next(v for v in new_rule["variants"] if v.lower() == variant)
                        )
                
                # Update AI metadata if present
                if "ai_generated" in new_rule:
                    existing_rule["ai_generated"] = True
                    existing_rule["last_ai_update"] = time.time()
            else:
                # Add as new rule
                integrated.append(new_rule)
        
        return integrated
    
    def generate_rules(self, genres: List[str], exclude_existing: bool = False, 
                      existing_rules: List[Dict] = None) -> Dict[str, Any]:
        """
        Main method to generate normalization rules using AI.
        
        Args:
            genres: List of genre strings
            exclude_existing: Whether to exclude genres already in rules
            existing_rules: List of existing normalization rules
            
        Returns:
            Dictionary with results
        """
        if not self.is_available():
            return {
                "success": False,
                "error": "AI service not available",
                "rules": []
            }
        
        try:
            # Build prompts
            system_prompt, user_prompt = self.build_prompt(
                genres, exclude_existing, existing_rules
            )
            
            # Call AI API
            response_text = self.call_ai_api(system_prompt, user_prompt)
            
            # Parse response
            raw_rules = self.parse_ai_response(response_text)
            
            # Validate against existing rules
            validation = self.validate_rules(raw_rules, existing_rules)
            
            return {
                "success": True,
                "raw_rules": raw_rules,
                "valid_rules": validation["valid_rules"],
                "conflicts": validation["conflicts"],
                "stats": {
                    "total_genres_analyzed": len(genres),
                    "raw_rules_count": len(raw_rules),
                    "valid_rules_count": validation["valid_count"],
                    "conflict_count": validation["conflict_count"]
                }
            }
            
        except Exception as e:
            logger.error(f"AI rule generation failed: {e}")
            return {
                "success": False,
                "error": str(e),
                "rules": []
            }


# Singleton instance
_ai_normalizer = None

def get_ai_normalizer() -> AIGenreNormalizer:
    """Get singleton instance of AI normalizer."""
    global _ai_normalizer
    if _ai_normalizer is None:
        _ai_normalizer = AIGenreNormalizer()
    return _ai_normalizer