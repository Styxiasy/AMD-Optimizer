"""OpenGL enum values used by the native GPU load.

PySide6 does not expose the ``GL_*`` constants on ``QOpenGLFunctions`` (in C++
they come from the GL headers, and the Python binding ships neither), so the
handful the renderer needs are declared here with their values from the
OpenGL 3.3 core specification.
"""
from __future__ import annotations

GL_COLOR_BUFFER_BIT = 0x00004000
GL_TRIANGLES = 0x0004

GL_VERTEX_SHADER = 0x8B31
GL_FRAGMENT_SHADER = 0x8B30
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82

GL_VENDOR = 0x1F00
GL_RENDERER = 0x1F01
GL_VERSION = 0x1F02
GL_SHADING_LANGUAGE_VERSION = 0x8B8C
