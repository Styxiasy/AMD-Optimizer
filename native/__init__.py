"""Native Qt desktop UI for PulseTune.

This package replaces the browser-based dashboard with a standalone Qt
application. It talks to the in-process ``engine.Manager`` directly (no
HTTP round-trip), so it is a genuine standalone program rather than a
webview. The GPU benchmark runs inside a ``QOpenGLWidget`` using desktop
OpenGL, porting the heavy DX12-class shader from WebGL2.
"""
