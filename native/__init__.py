"""Native Qt desktop UI for PulseTune.

This package replaces the browser-based dashboard with a standalone Qt
application. It talks to the in-process ``engine.Manager`` directly (no
HTTP round-trip), so it is a genuine standalone program rather than a
webview. The GPU benchmark runs inside a ``QOpenGLWidget`` using desktop
OpenGL (``gl_shader``/``gl_renderer``/``gl_widget``), and the auto-tuner's
built-in load renders the same scene offscreen (``gpu_load``) so it does not
depend on which view is open.
"""
