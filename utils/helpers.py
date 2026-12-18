"""
Shared helper utilities for route blueprints.
"""

import html


def unescape_path(s):
    """Decode HTML entities in a path string."""
    return html.unescape(s) if isinstance(s, str) else s
