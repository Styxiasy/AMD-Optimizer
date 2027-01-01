# PulseTune 1.4.2 — GPU load and the standalone window

Two complaints drove this: the project puts no meaningful load on the card, and
it should live in its own window instead of a browser. Both turned out to have
the same root cause: the native window never opened, so the app silently ran
the web dashboard in a browser instead, and the native stress test could never
have drawn a frame even if it had.

## Why the window never appeared

1. `native/gl_widget.py` did `from PySide6.QtOpenGL import QOpenGLWidget`.
   In every PySide6 6.x release that class lives in `PySide6.QtOpenGLWidgets`
   (checked against 6.5.0 and 6.12.1). The import raised, `app.py` caught it,
   and fell back to the browser dashboard — which is what has been on screen.
2. `native/views/dashboard.py` gave `HistoryChart` an `update(history)` method,
   shadowing `QWidget.update()` and calling it with no argument. The first
   status refresh therefore raised `TypeError` inside `MainWindow.__init__`,
   which again took the whole native window down at startup.
3. `native/gl_widget.py` asked for `QOpenGLVersionProfile.CoreProfile`. That
   constant does not exist (it is `QSurfaceFormat.CoreProfile`), and
   `QOpenGLVersionProfile` is imported from the wrong module as well, so
   `initializeGL` would have raised anyway.

## Why there was no GPU load

- No `QSurfaceFormat` was set before `QApplication`, so Qt chose the format
  itself; on Windows it can land on the software rasterizer (`opengl32sw`),
  where the CPU draws every frame and the card stays idle.
- PySide6 does not expose `glShaderSource`, `glGenVertexArrays` or the `GL_*`
  constants, so the old raw-GL setup could not compile or draw anything even
  with a good context.
- The stress scene rendered pure black: `march()` never wrote its `out` glow
  and density parameters, so the final `colP *= glow` multiplied the frame by
  an undefined value. Measured on a real GL core context: mean pixel 0.00.
- The widget was a 560x320 minimum box, one frame per paint, with vsync on.
  Even working, that is a screensaver, not a stress test.
- In the native app the auto-tuner's "built-in GPU load" had no implementation
  at all: nothing rendered and nothing posted FPS to its feed, so a native
  auto-tune had no FPS to measure.

## Files touched

| File | Why |
| --- | --- |
| `native/app.py` | Installs the global `QSurfaceFormat` (3.3 core, depth 24, no MSAA, swap interval 0) before `QApplication`. Also applies `theme.THEME`, which was written but never used, so the window came up in the plain Qt palette. |
| `native/gl_shader.py` (new) | The stress scene as GLSL 330 core: full-screen triangle from `gl_VertexID` (no vertex buffer to get wrong), per-pixel sample count as a uniform, and the `march()` outs actually written so the scene is visible. |
| `native/gl_quality.py` (new) | Qt-free logic: software-renderer detection and its plain-English message, work calibration, and `StressRun` (calibrate → warm up → count → sample). Tested without Qt or a GPU. |
| `native/gl_renderer.py` (new) | Shared GL plumbing for both the widget and the offscreen load, built on `QOpenGLShaderProgram` and `QOpenGLVertexArrayObject` because PySide6 has no `glShaderSource`/`glGenVertexArrays`. Reads and exposes `GL_RENDERER`/`GL_VENDOR`/GL version. |
| `native/gl_enums.py` (new) | The GL enum values PySide6 does not expose. |
| `native/gl_widget.py` | Rewritten. Correct import module, renders at the full device-pixel size of its view, calibrates per-pixel work so a frame takes ~10 ms, renders in a 12 ms budget per paint so the card stays busy between paints, `glFinish` per frame so the counter counts finished frames, reports the renderer, and refuses to run on a software renderer instead of reporting a fake FPS. |
| `native/gpu_load.py` (new) | Offscreen OpenGL load (1280x720, same scene, same calibration) that feeds the auto-tuner, plus `probe_renderer()` for a pre-flight check. Offscreen on purpose: a widget stops painting when the user changes view, and a lost feed would make the tuner's stability check fail and roll the profile back. |
| `native/views/benchmark.py` | Shows the renderer line, disables Start with an explanation on a software renderer, adds a fullscreen mode, shows resolution/work/frames while running, and passes those facts to the backend with the result. |
| `native/views/tune.py` | Starts and stops the native load to match the tuner's feed, posts its FPS to `record_feed`, shows the load's renderer and FPS, and refuses to start a built-in-load tune when OpenGL is software (the tune would measure an idle card). |
| `native/views/dashboard.py` | `HistoryChart.update(history)` → `set_history(history)`; the old name shadowed `QWidget.update()` and crashed the window at startup. |
| `native/main_window.py` | Fullscreen benchmark support (hides sidebar and header so the GL view fills the screen), Esc to leave it, and references kept for those widgets. |
| `engine/manager.py` | `finish_benchmark` now keeps optional, validated load facts from the client: `resolution`, `samples_per_pixel`, `frames`, `renderer`. Bogus values are dropped. Nothing else in the benchmark, tuner or safety logic changed. |
| `web/benchmark.js` | Same `march()` outs fix, so the `--web` canvas is not black either. Nothing else in the browser path changed. |
| `PulseTune.spec` | `hiddenimports` for `PySide6.QtOpenGLWidgets` and `PySide6.QtOpenGL` so the exe bundles the modules the widget imports. |
| `engine/__init__.py`, `packaging/version_info.txt`, `.github/workflows/windows-build.yml` | Version 1.4.2. |
| `tests/test_gl_quality.py` (new) | 22 tests: software detection, calibration, shader/Python constant pairing, the `StressRun` phase machine, and the benchmark summary keeping/dropping the new facts. |
| `README.md` | Rewritten sections for the benchmark, the auto-tune load, the FPS source, and the file map. |

## Verified here (Linux, Mesa llvmpipe, real Qt window under Xvfb)

- The launcher opens the native window and stays in it (`python app.py --mode
  sim`), version 1.4.2, no fallback to the browser.
- The shader compiles, links and renders on a real GL 3.3 core context at every
  sample count (1 to 16), with frame cost scaling linearly with the sample
  count.
- Software renderer detection and refusal: the Benchmark view shows
  `llvmpipe … vsync off`, disables Start, and explains why.
- With detection forced off (to simulate hardware), the widget ran a real
  benchmark: calibrated work, counted frames, emitted FPS samples, reported
  resolution/frames/renderer, and the summary stored them.
- The offscreen load rendered frames, and a real auto-tune in the app ran with
  a live FPS feed from it, then stopped the load on cancel.
- Fullscreen mode renders at the whole screen size (1142x955 here).
- All 121 tests pass; `--web` mode still serves the dashboard and the
  benchmark endpoints.

## Needs his machine

- Windows + the AMD driver: whether the default format lands on hardware
  OpenGL (the UI will now say so), and the real FPS/thermal numbers.
- The exe build (`.github/workflows/windows-build.yml` or
  `packaging\build_windows.bat`), and live ADLX tuning.
