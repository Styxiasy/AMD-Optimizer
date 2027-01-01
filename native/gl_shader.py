"""GLSL for the native GPU stress load (OpenGL 3.3 core).

The same shader is used by the on-screen benchmark widget and by the
offscreen load that feeds the auto-tuner. It is a port of the WebGL2 scene in
``web/benchmark.js``: a 180-step raymarcher over a six-level folding fractal
with per-iteration domain warping, six shadow-casting lights, a finite
difference normal, and one reflection bounce.

Two changes from the browser version:

* the full-screen triangle is generated from ``gl_VertexID``, so no vertex
  buffer or attribute setup can go wrong on a driver;
* the number of per-pixel samples is a uniform (``u_samples``) instead of a
  fixed 2x2 grid, so the caller can scale the work per pixel to the
  resolution and the card until a frame takes a measurable amount of time.

Keep ``MAX_SAMPLES`` in step with the loop bound in the fragment shader.
"""
from __future__ import annotations

# Upper bound for u_samples. The fragment shader's loop is compiled with this
# constant and breaks out early, so raising it here alone changes nothing.
MAX_SAMPLES = 16

VERTEX_SOURCE = """#version 330 core
void main() {
  // Full-screen triangle from the vertex id: (-1,-1), (3,-1), (-1,3).
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

FRAGMENT_SOURCE = """#version 330 core
out vec4 outColor;

uniform vec2 u_res;
uniform float u_time;
uniform int u_samples;

#define PI 3.14159265359
#define MAX_SAMPLES 16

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
    // Double per-iteration trig domain warp (cannot be hoisted out of the loop).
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
  // Write the accumulating outs. Leaving them unwritten (as the WebGL port
  // did) hands back undefined values, and the final colP *= glow then zeroes
  // the whole frame: the benchmark rendered pure black.
  glow = 1.0 - exp(-g * 0.25);
  density = den;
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
  int samples = clamp(u_samples, 1, MAX_SAMPLES);
  vec3 col = vec3(0.0);
  for (int s = 0; s < MAX_SAMPLES; s++) {
    if (s >= samples) break;
    // Vogel disc: one rotated ring of sub-pixel offsets for any sample count.
    float fi = float(s);
    float radius = sqrt((fi + 0.5) / float(samples));
    float angle = fi * 2.39996323;
    vec2 off = vec2(cos(angle), sin(angle)) * radius;

    vec2 uv = ((frag + off) * 2.0 - u_res) / min(u_res.x, u_res.y);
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
  col /= float(samples);
  col = col / (1.0 + col * 0.8);
  col = pow(col, vec3(0.85));
  outColor = vec4(col, 1.0);
}
"""
