"""OpenGL benchmark widget for the native UI.

Ports the DX12-class WebGL2 fractal shader from ``web/benchmark.js`` to
desktop OpenGL (core profile) so the GPU stress test runs inside the Qt
window instead of a browser. It renders continuously, counts frames, and
reports achieved FPS to a callback so the backend can record the feed.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QOpenGLVersionProfile
from PySide6.QtOpenGL import (
    QOpenGLFunctions_3_3_Core,
    QOpenGLWidget,
)

VERTEX_SOURCE = """#version 330 core
layout(location = 0) in vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}
"""

FRAGMENT_SOURCE = """#version 330 core
out vec4 outColor;

uniform vec2 u_res;
uniform float u_time;

#define PI 3.14159265359

mat2 rot(float a) {
  float c = cos(a);
  float s = sin(a);
  return mat2(c, -s, s, c);
}

float smin(float a, float b, float k) {
  float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
  return mix(b, a, h) - k * h * (1.0 - h);
}

float sdSphere(vec3 p, float r) { return length(p) - r; }

float sdTorus(vec3 p, vec2 t) {
  vec2 q = vec2(length(p.xz) - t.x, p.y);
  return length(q) - t.y;
}

// Folded fractal with six fold levels, each rotated by time.
float sdFractal(vec3 p) {
  float scale = 1.0;
  float d = 1e9;
  for (int i = 0; i < 6; i++) {
    float fi = float(i);
    float a = u_time * 0.15 + fi * 0.31;
    p.xy *= rot(a + fi * 0.13);
    p.yz *= rot(a * 0.8 + fi * 0.07);
    p = abs(p) - vec3(0.42) * scale;
    d = min(d, length(p) - 0.16 * scale);
    scale *= 0.5;
  }
  return d;
}

float sdScene(vec3 p) {
  float f = sdFractal(p);
  float sphere = sdSphere(p - vec3(0.0, 0.0, 0.0), 0.85);
  float torus = sdTorus(p - vec3(0.0, 0.3, 0.0), vec2(1.25, 0.35));
  float d = smin(f, sphere, 0.22);
  d = smin(d, torus, 0.16);
  d = min(d, p.y + 2.0);
  return d;
}

vec3 calcNormal(vec3 p) {
  vec2 e = vec2(1.0, -1.0);
  float h = 0.0015;
  return normalize(
    e.xyy * sdScene(p + e.xyy * h) +
    e.yyx * sdScene(p + e.yyx * h) +
    e.yxy * sdScene(p + e.yxy * h) +
    e.xxx * sdScene(p + e.xxx * h)
  );
}

float softShadow(vec3 ro, vec3 rd, float mint, float maxt, float k) {
  float res = 1.0;
  float t = mint;
  for (int i = 0; i < 16; i++) {
    float h = sdScene(ro + rd * t);
    if (h < 0.0015) return 0.0;
    res = min(res, k * h / t);
    t += clamp(h, 0.01, 0.25);
    if (t > maxt) break;
  }
  return clamp(res, 0.0, 1.0);
}

bool march(vec3 ro, vec3 rd, out vec3 hp, out vec3 hn, out float glow, out float density) {
  float t = 0.08;
  float g = 0.0;
  float den = 0.0;
  bool hit = false;
  for (int i = 0; i < 180; i++) {
    float fi = float(i);
    vec3 p = ro + rd * t;
    float w1 = u_time * 0.2 + 0.1 * sin(u_time * 0.4 + fi * 0.05);
    float w2 = 0.3 + u_time * 0.08 + 0.08 * cos(u_time * 0.3 + fi * 0.04);
    vec3 q = p;
    q.xz *= rot(w1);
    q.xy *= rot(w2);
    q.yz *= rot(w1 * 0.7);
    float d = sdScene(q);
    den += exp(-t * 0.3);
    g += (0.03 / max(0.03, d * d + 0.015)) * exp(-t * 0.3);
    if (d < 0.0018) { hit = true; hp = q; break; }
    t += clamp(d, 0.03, 0.6) * 0.6;
    if (t > 14.0) break;
  }
  if (hit) hn = calcNormal(hp);
  return hit;
}

const vec3 LP[6] = vec3[6](
  vec3(4.0, 5.0, 3.0), vec3(-4.0, 4.0, 3.0), vec3(0.0, 6.0, -4.0),
  vec3(5.0, -2.0, 4.0), vec3(-5.0, -1.0, 3.0), vec3(1.0, 3.0, 5.0)
);
const vec3 LC[6] = vec3[6](
  vec3(1.0, 0.7, 0.4), vec3(0.4, 0.7, 1.0), vec3(0.5, 1.0, 0.7),
  vec3(1.0, 0.5, 0.7), vec3(0.7, 0.6, 1.0), vec3(0.4, 1.0, 0.9)
);

void shade(vec3 pos, vec3 nrm, out vec3 light) {
  light = vec3(0.0);
  for (int i = 0; i < 6; i++) {
    vec3 ld = normalize(LP[i] - pos);
    float dist = length(LP[i] - pos);
    float atten = 1.0 / (1.0 + 0.04 * dist * dist);
    float diff = max(dot(nrm, ld), 0.0);
    float sh = softShadow(pos + nrm * 0.02, ld, 0.02, dist, 8.0);
    light += LC[i] * diff * atten * sh;
  }
  light += vec3(0.06, 0.07, 0.09);
}

void main() {
  vec2 frag = gl_FragCoord.xy;
  vec3 col = vec3(0.0);
  for (int s = 0; s < 4; s++) {
    float sx = mod(float(s), 2.0) - 0.5;
    float sy = mod(floor(float(s) / 2.0), 2.0) - 0.5;
    vec2 uv = ((frag + vec2(sx, sy)) * 2.0 - u_res) / min(u_res.x, u_res.y);
    vec3 ro = vec3(0.0, 0.2, -4.2);
    vec3 rd = normalize(vec3(uv, 1.6));
    float ang = u_time * 0.05;
    mat2 cr = rot(ang);
    ro.xz = cr * ro.xz;
    rd.xz = cr * rd.xz;
    vec3 hp; vec3 hn; float glow; float den;
    bool hit = march(ro, rd, hp, hn, glow, den);
    float ao = clamp(1.0 - den * 0.012, 0.0, 1.0);
    vec3 colP = vec3(0.18, 0.32, 0.55) * ao;
    vec3 light = vec3(0.0);
    if (hit) {
      shade(hp, hn, light);
      colP += light;
      colP += vec3(1.0, 0.5, 0.2) * pow(clamp(glow * 0.3, 0.0, 1.0), 2.0);
      vec3 roR = hp + hn * 0.02;
      vec3 rdR = reflect(rd, hn);
      vec3 hpR; vec3 hnR; float gR; float denR;
      bool hitR = march(roR, rdR, hpR, hnR, gR, denR);
      vec3 reflCol;
      if (hitR) {
        reflCol = vec3(0.25, 0.4, 0.6) * ao + vec3(0.1, 0.15, 0.2) * gR;
      } else {
        reflCol = mix(vec3(0.08, 0.12, 0.2), vec3(0.25, 0.4, 0.6), clamp(gR, 0.0, 1.0));
      }
      colP += reflCol * 0.45;
    }
    colP *= glow;
    col += colP;
  }
  col /= 4.0;
  col = col / (1.0 + col * 0.8);
  col = pow(col, vec3(0.85));
  outColor = vec4(col, 1.0);
}
"""


class BenchmarkGLWidget(QOpenGLWidget):
    """Renders the DX12-class fractal scene and measures achieved FPS.

    Emits ``fps_sample`` (rounded FPS) on each sample window so the view can
    feed the backend. The GL context is created with a core 3.3 profile so
    the desktop shader compiles.
    """

    fps_sample = Signal(float, float)  # fps, elapsed_s
    finished = Signal(list)            # list of fps samples

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(560, 320)
        self._funcs: QOpenGLFunctions_3_3_Core | None = None
        self._program = None
        self._vao = None
        self._buffer = None
        self._u_res = None
        self._u_time = None

        self._running = False
        self._duration = 0.0
        self._started_at = 0.0
        self._elapsed = 0.0
        self._warmup_end = 0.0
        self._frames = 0
        self._frames_at_sample = 0
        self._last_sample_at = 0.0
        self._samples: list[float] = []
        self._timer = QTimer(self)
        self._timer.setTimerType(1)  # coarse-ish but we drive via paintGL
        self._timer.timeout.connect(self._on_timer)

    # ------------------------------------------------------------------ GL
    def initializeGL(self):
        profile = QOpenGLVersionProfile()
        profile.setVersion(3, 3)
        profile.setProfile(QOpenGLVersionProfile.CoreProfile)
        self._funcs = QOpenGLFunctions_3_3_Core(profile)
        if self._funcs is None:
            raise RuntimeError("OpenGL 3.3 core context is not available.")
        self._funcs.glClearColor(0.027, 0.04, 0.06, 1.0)
        self._init_resources()

    def _init_resources(self):
        f = self._funcs

        def compile(type_, src):
            sh = f.glCreateShader(type_)
            f.glShaderSource(sh, src)
            f.glCompileShader(sh)
            if not f.glGetShaderiv(sh, f.GL_COMPILE_STATUS):
                log = f.glGetShaderInfoLog(sh)
                f.glDeleteShader(sh)
                raise RuntimeError("Shader compile failed: " + log)
            return sh

        vs = compile(f.GL_VERTEX_SHADER, VERTEX_SOURCE)
        fs = compile(f.GL_FRAGMENT_SHADER, FRAGMENT_SOURCE)
        prog = f.glCreateProgram()
        f.glAttachShader(prog, vs)
        f.glAttachShader(prog, fs)
        f.glLinkProgram(prog)
        f.glDeleteShader(vs)
        f.glDeleteShader(fs)
        if not f.glGetProgramiv(prog, f.GL_LINK_STATUS):
            raise RuntimeError("Shader link failed: " + f.glGetProgramInfoLog(prog))
        self._program = prog

        self._vao = f.glGenVertexArrays(1)
        f.glBindVertexArray(self._vao)
        self._buffer = f.glGenBuffers(1)
        f.glBindBuffer(f.GL_ARRAY_BUFFER, self._buffer)
        verts = [-1.0, -1.0, 3.0, -1.0, -1.0, 3.0]
        f.glBufferData(f.GL_ARRAY_BUFFER, len(verts) * 4, verts, f.GL_STATIC_DRAW)
        f.glEnableVertexAttribArray(0)
        f.glVertexAttribPointer(0, 2, f.GL_FLOAT, False, 0, 0)
        f.glBindVertexArray(0)
        self._u_res = f.glGetUniformLocation(prog, "u_res")
        self._u_time = f.glGetUniformLocation(prog, "u_time")

    def paintGL(self):
        f = self._funcs
        if f is None or self._program is None:
            return
        now_ms = self._elapsed * 1000.0
        f.glViewport(0, 0, self.width(), self.height())
        f.glClear(f.GL_COLOR_BUFFER_BIT)
        f.glUseProgram(self._program)
        f.glUniform2f(self._u_res, float(self.width()), float(self.height()))
        f.glUniform1f(self._u_time, now_ms / 1000.0)
        f.glBindVertexArray(self._vao)
        f.glDrawArrays(f.GL_TRIANGLES, 0, 3)
        f.glBindVertexArray(0)
        # Finish (not flush) so this frame's GPU work is fully complete
        # before we count it and before Qt swaps it to the screen. This is
        # required for an accurate stress test:
        #   - the frame counter must reflect frames the GPU actually
        #     rendered, not just submissions (flush would let the 1 ms timer
        #     race ahead and report a bogus ~1600 fps),
        #   - the swap must present a complete frame, not a partially
        #     rendered one (flush races the next clear/draw and shows black).
        # The GUI thread is intentionally busy for the duration of each
        # heavy shader frame — that is the point of a GPU stress test, and
        # it naturally paces the event loop to real GPU throughput.
        f.glFinish()
        self._frames += 1

    def resizeGL(self, w, h):
        if self._funcs is not None:
            self._funcs.glViewport(0, 0, w, h)

    # ------------------------------------------------------------ lifecycle
    def start(self, duration_s: float):
        """Begin a benchmark run. Renders continuously and reports FPS."""
        self.stop()
        self._duration = float(duration_s)
        self._samples = []
        self._running = True
        self._frames = 0
        self._frames_at_sample = 0
        self._started_at = _now()
        self._elapsed = 0.0
        self._last_sample_at = 0.0
        # Warm-up: let clocks ramp and the pipeline settle before counting.
        self._warmup_end = self._started_at + 0.7
        self._timer.start(1)

    def stop(self):
        self._running = False
        self._timer.stop()

    def _on_timer(self):
        if not self._running:
            return
        now = _now()
        self._elapsed = now - self._started_at
        # Only count frames after warm-up completes.
        if now < self._warmup_end:
            return
        # Drive continuous rendering: Qt calls paintGL on timer + expose.
        self.update()
        # Sample every 0.5s.
        if self._last_sample_at == 0.0:
            self._last_sample_at = now
        if now - self._last_sample_at >= 0.5:
            dt = now - self._last_sample_at
            win_frames = self._frames - self._frames_at_sample
            if dt > 0 and win_frames > 0:
                fps = win_frames / dt
                self._samples.append(round(fps, 1))
                self.fps_sample.emit(fps, self._elapsed)
            self._last_sample_at = now
            self._frames_at_sample = self._frames
        if self._duration and self._elapsed >= self._duration:
            # Capture tail.
            tail = now - self._last_sample_at
            if tail >= 0.2:
                win_frames = self._frames - self._frames_at_sample
                if tail > 0 and win_frames > 0:
                    self._samples.append(round(win_frames / tail, 1))
            self._running = False
            self._timer.stop()
            self.finished.emit(list(self._samples))

    def cleanupGL(self):
        f = self._funcs
        if f is None:
            return
        if self._program:
            f.glDeleteProgram(self._program)
            self._program = None
        if self._vao:
            f.glDeleteVertexArrays(1, [self._vao])
            self._vao = None
        if self._buffer:
            f.glDeleteBuffers(1, [self._buffer])
            self._buffer = None


def _now() -> float:
    import time

    return time.monotonic()
