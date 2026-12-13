"""Application entry point for running ParkCare locally or via CLI."""

import argparse
import os

from app import create_app, init_database


# WSGI/CLI application instance
app = create_app()


def _env_flag(name: str) -> bool:
    """Return True when a boolean environment variable is explicitly enabled."""
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def main() -> None:
    """Parse CLI arguments to initialize/maintain the database or start the HTTP server."""
    parser = argparse.ArgumentParser(description="Run the ParkCare web application.")
    parser.add_argument(
        "--init-db",
        action="store_true",
        help="Initialize the database schema, seed parks, and exit.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("HOST", "127.0.0.1"),
        help="Host interface to bind (default: 127.0.0.1 or HOST env var).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "5000")),
        help="Port to listen on (default: 5000 or PORT env var).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable Flask debug mode locally (disabled by default for safety).",
    )
    args = parser.parse_args()

    if args.init_db:
        init_database(app)
        print("ParkCare database initialized successfully.")
        return

    debug_enabled = args.debug or _env_flag("FLASK_DEBUG")
    app.run(host=args.host, port=args.port, debug=debug_enabled)


if __name__ == "__main__":
    main()
