"""PulseTune engine: safety limits, tuning, providers, and local server."""

# Single source of truth for the app version. app.py and engine/server.py
# both import this, so the banner, the HTTP server banner, /api/health, and
# the CLI --version can never drift apart again.
VERSION = "1.4.3"
