"""
WSGI entry point for production servers (gunicorn, waitress, etc.).

Usage:
    flask run              (uses FLASK_APP=wsgi.py)
    waitress-serve wsgi:app
    gunicorn wsgi:app
"""

from app import create_app

app = create_app()
