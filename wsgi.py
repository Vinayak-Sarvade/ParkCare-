"""Production WSGI entry point for Gunicorn and PaaS hosting."""

from app import create_app


app = create_app()
application = app
