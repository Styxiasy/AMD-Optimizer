// WebGL2 GPU load used by the benchmark and by the auto-tuner.
// It renders a DX12-class heavy scene at 2560x1440 and synchronises each
// frame, measuring achieved frame rate instead of trusting requestAnimationFrame's
// VSync rate. The shader is deliberately extreme so the GPU is genuinely saturated:
// 2x2 supersampling, a 180-step raymarcher with a six-level folding fractal,
// double per-iteration trig domain warping, six shadow-casting lights, an
// ambient-occlusion accumulation, finite-difference normals, and a reflection
// bounce. This matches the work a modern DX12 renderer does per pixel, so the
// measured FPS reflects real render throughput.

const VERTEX_SOURCE = `#version 300 es
precision highp float;
in vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}`;

const FRAGMENT_SOURCE = `#version 300 es
precision highp float;
uniform vec2 u_res;
uniform float u_time;
out vec4 outColor;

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

float sdSphere(vec3 p, float r) {
  return length(p) - r;
}

float sdTorus(vec3 p, vec2 t) {
  vec2 q = vec2(length(p.xz) - t.x, p.y);
  return length(q) - t.y;
}

// Folded fractal with six fold levels, each rotated by time. Each level does
// two trig rotations, so the fold chain alone is heavy trig that cannot be
// hoisted.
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
    if (d < 0.0018) {
      hit = true;
      hp = q;
      break;
    }
    t += clamp(d, 0.03, 0.6) * 0.6;
    if (t > 14.0) break;
  }
  if (hit) {
    hn = calcNormal(hp);
  }
  // Write the accumulating outs. Leaving them unwritten (as this port did)
  // hands back undefined values, and the final colP *= glow then zeroes the
  // whole frame, so the benchmark rendered pure black.
  glow = 1.0 - exp(-g * 0.25);
  density = den;
  return hit;
}

const vec3 LP[6] = vec3[6](
  vec3(4.0, 5.0, 3.0),
  vec3(-4.0, 4.0, 3.0),
  vec3(0.0, 6.0, -4.0),
  vec3(5.0, -2.0, 4.0),
  vec3(-5.0, -1.0, 3.0),
  vec3(1.0, 3.0, 5.0)
);
const vec3 LC[6] = vec3[6](
  vec3(1.0, 0.7, 0.4),
  vec3(0.4, 0.7, 1.0),
  vec3(0.5, 1.0, 0.7),
  vec3(1.0, 0.5, 0.7),
  vec3(0.7, 0.6, 1.0),
  vec3(0.4, 1.0, 0.9)
);

// Six shadow-casting lights, each with its own attenuation and soft shadow.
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

  // 2x2 supersampling: four SDF evaluations per pixel for edge-quality AA and
  // quadruple the fragment work.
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

    vec3 hp;
    vec3 hn;
    float glow;
    float den;
    bool hit = march(ro, rd, hp, hn, glow, den);

    float ao = clamp(1.0 - den * 0.012, 0.0, 1.0);
    vec3 base = vec3(0.18, 0.32, 0.55);
    vec3 colP = base * ao;

    vec3 light = vec3(0.0);
    if (hit) {
      shade(hp, hn, light);
      colP += light;
      colP += vec3(1.0, 0.5, 0.2) * pow(clamp(glow * 0.3, 0.0, 1.0), 2.0);

      // One reflection bounce with its own march, then a cheap emissive tint.
      vec3 roR = hp + hn * 0.02;
      vec3 rdR = reflect(rd, hn);
      vec3 hpR;
      vec3 hnR;
      float gR;
      float denR;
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
}`;

const WIDTH = 2560;
const HEIGHT = 1440;

export class BenchmarkEngine {
  constructor() {
    this.running = false;
    this.raf = 0;
    this.gl = null;
    this.program = null;
    this.buffer = null;
    this.pixel = new Uint8Array(4);
    this._tick = this._tick.bind(this);
  }

  _compile(gl) {
    const compile = (type, source) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        const log = gl.getShaderInfoLog(shader) || "unknown shader error";
        gl.deleteShader(shader);
        throw new Error("GPU shader compile failed: " + log);
      }
      return shader;
    };
    const vs = compile(gl.VERTEX_SHADER, VERTEX_SOURCE);
    const fs = compile(gl.FRAGMENT_SHADER, FRAGMENT_SOURCE);
    const program = gl.createProgram();
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      const log = gl.getProgramInfoLog(program) || "unknown link error";
      gl.deleteProgram(program);
      throw new Error("GPU shader link failed: " + log);
    }
    return program;
  }

  // duration: seconds for a fixed run, or null/0 for an indefinite load.
  start(canvas, options = {}) {
    this.stop(true);
    const duration = options.duration ? Number(options.duration) : null;
    const onSample = options.onSample || (() => {});
    const onFeed = options.onFeed || (() => {});
    const onProgress = options.onProgress || (() => {});
    const onComplete = options.onComplete || (() => {});
    const onError = options.onError || (() => {});

    this.canvas = canvas;
    // The render size is the load knob: more pixels is more work per frame.
    this.width = Number(options.width) > 0 ? Math.round(Number(options.width)) : WIDTH;
    this.height = Number(options.height) > 0 ? Math.round(Number(options.height)) : HEIGHT;
    canvas.width = this.width;
    canvas.height = this.height;
    const gl = canvas.getContext("webgl2", {
      alpha: false,
      antialias: false,
      depth: false,
      stencil: false,
      preserveDrawingBuffer: false,
      powerPreference: "high-performance",
    });
    if (!gl) {
      const error = new Error(
        "WebGL 2 is not available. Enable hardware acceleration in the browser or use a Chromium-based browser."
      );
      onError(error);
      throw error;
    }
    this.gl = gl;

    let program;
    try {
      program = this._compile(gl);
    } catch (error) {
      onError(error);
      throw error;
    }
    this.program = program;

    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]),
      gl.STATIC_DRAW
    );
    const location = gl.getAttribLocation(program, "a_pos");
    gl.enableVertexAttribArray(location);
    gl.vertexAttribPointer(location, 2, gl.FLOAT, false, 0, 0);
    this.buffer = buffer;
    this.uRes = gl.getUniformLocation(program, "u_res");
    this.uTime = gl.getUniformLocation(program, "u_time");

    this.duration = duration;
    this.onSample = onSample;
    this.onFeed = onFeed;
    this.onProgress = onProgress;
    this.onComplete = onComplete;
    this.onError = onError;
    this.samples = [];
    this.running = true;
    this.countStart = null;
    this.startedAt = performance.now();
    this.lastSampleAt = 0;
    this.frames = 0;
    this.framesAtLastSample = 0;
    this.lastProgressAt = 0;
    this.finalized = false;

    this._contextLost = (event) => {
      event.preventDefault();
      if (!this.running) return;
      this.stop(true);
      onError(new Error("The WebGL context was lost during the benchmark."));
    };
    canvas.addEventListener("webglcontextlost", this._contextLost, { once: true });

    this.raf = requestAnimationFrame(this._tick);
    return this;
  }

  _draw(time) {
    const gl = this.gl;
    if (!gl || !this.program) return;
    gl.viewport(0, 0, this.width, this.height);
    gl.useProgram(this.program);
    gl.uniform2f(this.uRes, this.width, this.height);
    gl.uniform1f(this.uTime, time);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    // Force the GPU work to finish so the frame count reflects real throughput.
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, this.pixel);
  }

  _tick() {
    if (!this.running) return;
    const now = performance.now();

    // Warm-up: the extreme DX12-class pipeline needs a longer settle before
    // counting frames, so the clocks ramp up and the queue fills.
    if (this.countStart === null) {
      this._draw((now - this.startedAt) / 1000);
      if (now - this.startedAt >= 700) {
        this.countStart = performance.now();
        this.startedAt = this.countStart;
        this.lastSampleAt = this.countStart;
        this.frames = 0;
        this.framesAtLastSample = 0;
        this.lastProgressAt = 0;
      }
      this.raf = requestAnimationFrame(this._tick);
      return;
    }

    const workStart = performance.now();
    while (performance.now() - workStart < 11) {
      this._draw((performance.now() - this.countStart) / 1000);
      this.frames += 1;
      if (performance.now() - workStart >= 11) break;
    }

    const now2 = performance.now();
    const elapsed = (now2 - this.countStart) / 1000;
    const sinceSample = (now2 - this.lastSampleAt) / 1000;

    if (sinceSample >= 0.5) {
      const windowFrames = this.frames - this.framesAtLastSample;
      const fps = windowFrames / sinceSample;
      if (Number.isFinite(fps) && fps > 0) {
        const rounded = Math.round(fps * 10) / 10;
        this.samples.push(rounded);
        this.onSample(fps, elapsed);
        this.onFeed(rounded, elapsed);
      }
      this.lastSampleAt = now2;
      this.framesAtLastSample = this.frames;
    }

    if (now2 - this.lastProgressAt >= 200) {
      this.lastProgressAt = now2;
      const progress = this.duration ? Math.min(1, elapsed / this.duration) : null;
      this.onProgress({ elapsed, progress, totalFrames: this.frames });
    }

    if (this.duration && elapsed >= this.duration) {
      // Capture the tail of the last partial sample window.
      const tail = (now2 - this.lastSampleAt) / 1000;
      if (tail >= 0.2) {
        const windowFrames = this.frames - this.framesAtLastSample;
        const fps = windowFrames / tail;
        if (Number.isFinite(fps) && fps > 0) {
          this.samples.push(Math.round(fps * 10) / 10);
        }
      }
      this._finish(Math.min(this.duration, elapsed));
      return;
    }

    this.raf = requestAnimationFrame(this._tick);
  }

  // Drawing-buffer size of the current run, for the result record.
  renderSize() {
    return `${this.width || WIDTH}x${this.height || HEIGHT}`;
  }

  _finish(elapsed) {
    if (this.finalized) return;
    this.finalized = true;
    this.running = false;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
    if (this.canvas) {
      this.canvas.removeEventListener("webglcontextlost", this._contextLost);
    }
    const samples = this.samples.slice();
    this.onProgress({ elapsed, progress: 1, totalFrames: this.frames });
    this.onComplete(samples, elapsed);
    this._release();
  }

  _release() {
    const gl = this.gl;
    if (gl) {
      try {
        if (this.program) gl.deleteProgram(this.program);
        if (this.buffer) gl.deleteBuffer(this.buffer);
      } catch (_) {
        // Ignore cleanup errors on a lost context.
      }
    }
    this.program = null;
    this.buffer = null;
  }

  // Stop immediately without firing onComplete. Safe to call repeatedly.
  stop(silent = true) {
    this.running = false;
    if (this.raf) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    }
    if (this.canvas && this._contextLost) {
      this.canvas.removeEventListener("webglcontextlost", this._contextLost);
    }
    this._release();
    if (!silent) this.finalized = true;
  }
}
