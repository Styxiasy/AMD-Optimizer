// WebGL2 GPU load used by the benchmark and by the auto-tuner.
// It renders a heavy fractal field at 1920x1080, synchronises each frame,
// and measures achieved frame rate instead of trusting requestAnimationFrame's
// VSync rate. The shader is deliberately heavy (many raymarching iterations,
// per-iteration trig domain warping, ambient occlusion, and a second light) so
// the GPU is genuinely saturated and the measured FPS reflects real throughput.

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

mat2 rot(float a) {
  float c = cos(a);
  float s = sin(a);
  return mat2(c, -s, s, c);
}

void main() {
  vec2 uv = (gl_FragCoord.xy * 2.0 - u_res) / min(u_res.x, u_res.y);
  vec3 ro = vec3(0.0, 0.0, -3.1);
  vec3 rd = normalize(vec3(uv, 1.55));
  float t = 0.12;
  float glow = 0.0;
  float density = 0.0;

  // Heavy raymarcher: 200 iterations, a four-level folding fractal, a
  // per-iteration trig domain warp (which cannot be hoisted), and an
  // ambient-occlusion accumulation. This saturates the GPU so the measured
  // frame rate is a real throughput number, not a light-load idle number.
  for (int i = 0; i < 200; i++) {
    float fi = float(i);
    vec3 p = ro + rd * t;
    float w1 = u_time * 0.17 + 0.12 * sin(u_time * 0.31 + fi * 0.04);
    float w2 = 0.38 + u_time * 0.06 + 0.09 * cos(u_time * 0.23 + fi * 0.03);
    p.xz *= rot(w1);
    p.xy *= rot(w2);
    vec3 q = p;
    float d = length(q) - 0.92;
    q = abs(q) - vec3(0.56, 0.56, 0.56);
    d = min(d, length(q) - 0.36);
    q = abs(q) - vec3(0.27, 0.27, 0.27);
    d = min(d, length(q) - 0.15);
    q = abs(q) - vec3(0.13, 0.13, 0.13);
    d = min(d, length(q) - 0.07);
    density += exp(-t * 0.32);
    glow += (0.045 / max(0.045, d * d + 0.02)) * exp(-t * 0.32);
    if (d < 0.002) break;
    t += clamp(d, 0.028, 0.55) * 0.58;
    if (t > 9.5) break;
  }

  float ao = clamp(1.0 - density * 0.012, 0.0, 1.0);

  vec3 amber = vec3(1.0, 0.30, 0.06);
  vec3 teal = vec3(0.08, 0.72, 0.68);
  vec3 blue = vec3(0.13, 0.22, 0.62);
  vec3 col = mix(blue, teal, smoothstep(-1.3, 1.3, uv.x + 0.35 * sin(u_time * 0.27)));
  col = mix(col, amber, smoothstep(0.25, 1.45, glow));
  col += amber * pow(max(0.0, glow * 0.23), 2.2);

  // Second light term for extra ALU work and richer shading.
  vec3 lightDir = normalize(vec3(0.4, 0.8, 0.45));
  float lambert = max(dot(normalize(vec3(uv * 0.5, 1.0)), lightDir), 0.0);
  col *= (0.75 + 0.25 * lambert);

  col *= ao;
  col *= 0.05;
  float vig = clamp(1.0 - 0.42 * dot(uv, uv), 0.0, 1.0);
  col *= vig;
  col = col / (1.0 + col * 0.8);
  col = pow(col, vec3(0.82));
  outColor = vec4(col, 1.0);
}`;

const WIDTH = 1920;
const HEIGHT = 1080;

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
    canvas.width = WIDTH;
    canvas.height = HEIGHT;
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
    gl.viewport(0, 0, WIDTH, HEIGHT);
    gl.useProgram(this.program);
    gl.uniform2f(this.uRes, WIDTH, HEIGHT);
    gl.uniform1f(this.uTime, time);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    // Force the GPU work to finish so the frame count reflects real throughput.
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, this.pixel);
  }

  _tick() {
    if (!this.running) return;
    const now = performance.now();

    // Warm-up: compile pipelines and fill the queue before counting frames.
    // The heavy shader needs a longer settle than a light one.
    if (this.countStart === null) {
      this._draw((now - this.startedAt) / 1000);
      if (now - this.startedAt >= 500) {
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
