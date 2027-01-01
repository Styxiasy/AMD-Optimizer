# PulseTune 1.4.3 — the fan curve stops shouting

One complaint drove this: "البرنامج عنيف اوي في التعامل مع كيرف المراوح" — the
program is far too aggressive in how it handles the fan curve. It was right, and
the curve itself was the problem, not the preset picked on top of it.

## Why the old curve was loud

- It started at 45 °C and gave 45% fan there (58% on the aggressive curve). On an
  idle RX 6650 XT, sitting at 45 °C, the fan was already at half speed.
- `min_fan_pct` defaulted to 35%, and every curve was scaled inside
  `min_fan_pct .. max_fan_pct`, so no curve could ever drop below 35%: fan stop
  and zero-RPM were unreachable, whatever the card was doing.
- Six points over a 40 °C span meant the balanced curve went 61% at 63 °C to 73%
  at 72 °C. A 12-point jump over 9 °C is audible as a ramp.
- `sanitize_fan_curve()` clamped every custom point up to `min_fan_pct` as well,
  so a gentle hand-written curve was floored at 35% too.
- The auto-tuner ran every trial on the aggressive curve, so auto-tuning was the
  loudest thing the app did.

## What 1.4.3 does

- **A real fan-stop zone.** Below the fan-stop temperature (`fan_stop_c`, default
  50 °C, adjustable in Safety) the curve's first point is 0%, or the hardware's
  own minimum speed when the card cannot stop its fan. The curve is built from
  that stop temperature up to `edge_limit_c`, so the zone moves with the card.
- **Nine points, a gentler ramp.** No step inside the balanced ramp is larger
  than 15 points, and the curve is convex: quiet through the middle of the
  range, steep only near the hard limit.
- **A new `quiet` preset**, with its stop zone five degrees higher than
  `balanced` (fan off to 55 °C at the default stop temperature).
- **`aggressive` is the guard's curve now**, not a general-purpose one. It never
  stops the fan (it starts at `min_fan_pct`) and it no longer sits at 58% at
  45 °C.
- **`min_fan_pct` default 35% → 20%** (`SAFETY_RANGES` already allowed 20).
  Per-card envelopes in `engine/cards.py` follow. The deliberately conservative
  generic envelope for unregistered cards stays at 40%.
- **Custom curves keep their stop zone.** `sanitize_fan_curve()` only floors a
  point at `min_fan_pct` when the point is above the fan-stop temperature; below
  it, a point may sit at the hardware minimum.
- **The auto-tuner searches on `balanced`.** The emergency profile keeps
  `aggressive`.
- **An envelope saved by 1.4.2 is migrated.** A saved safety dict with no
  `fan_stop_c` still carries the old 35% floor, so on first load it moves to the
  new 20% minimum (only when it is still the old default) and gets the 50 °C
  fan-stop temperature. A minimum the user chose himself is kept.

### Default curves (RX 6650 XT envelope, 20% minimum, 100% at 85 °C)

| Preset | Curve |
| --- | --- |
| `quiet` | 55 °C → 0%, 59 → 22%, 63 → 27%, 68 → 33%, 74 → 40%, 78 → 52%, 81 → 68%, 83 → 85%, 85 → 100% |
| `balanced` | 50 °C → 0%, 54 → 24%, 60 → 31%, 66 → 40%, 72 → 50%, 77 → 60%, 81 → 75%, 83 → 87%, 85 → 100% |
| `aggressive` | 50 °C → 20%, 54 → 32%, 60 → 44%, 66 → 58%, 72 → 72%, 77 → 84%, 81 → 92%, 83 → 96%, 85 → 100% |

For comparison, 1.4.2 at the same temperatures: balanced 45 °C → 45%, 63 → 61%,
72 → 73%; aggressive 45 °C → 58%, 72 → 88%.

### Safety is unchanged

Curves stay monotonic, are clamped to the driver's reported temperature and
speed ranges, and still reach `max_fan_pct` at `edge_limit_c`. The edge and
hotspot limits, the thermal guard, its emergency profile and its rollback are
untouched. A new validation rule keeps the fan-stop temperature at least 10 °C
below the edge target, so a stop zone can never sit on top of the comfort
target.

### The trade this makes

A quieter curve cools less, so the auto-tuner has less thermal headroom to
spend on clocks. In the simulation model, with the default hotspot target of
90 °C, every power candidate now stops at the temperature target and the tuner
saves a stock-clock profile instead of +200 MHz. That is the tuner doing its
job — it will not save a profile that runs over the target — but it is a real
change in what auto-tune returns, and the tuner says so in its result message.
Raising the hotspot target (up to 95 °C, still 5 °C under the hard limit) gives
it room again, and the tests cover that path.

## Benchmark: readings and load in one place

The same build answers the follow-up about the benchmark view.

- The native Benchmark view now has a **Live readings** panel: FPS, edge
  temperature, hotspot temperature, core clock, fan speed, power and elapsed
  time, all in one card, fed from the same status sample the dashboard uses.
- **Quality is a setting, not a constant.** A new selector picks the frame time
  the run calibrates towards — Low (5 ms), Medium (10 ms, the old fixed value),
  High (16 ms), Ultra (24 ms), Extreme (40 ms) — so the user decides how heavy
  the stress test is. Calibration still scales the per-pixel work, so every
  level works at any resolution, and the level is recorded with the result.
- The web dashboard gets the same idea as a render-size choice (720p, 1080p,
  1440p, 4K) plus a live readings line over the render.
- **Vulkan is not in this build.** The renderer is an OpenGL 3.3 core path built
  on `QOpenGLShaderProgram`; PySide6 exposes no Vulkan surface or
  `QVulkanInstance` binding at all, so a Vulkan backend means a separate
  pipeline (instance, device, swapchain, render pass, pipelines, semaphores),
  SPIR-V shaders, and a native window handle from Qt — not a flag on the
  existing one. It is written up here rather than promised in the UI.

## Files touched

| File | Why |
| --- | --- |
| `engine/safety.py` | Fan-stop zone, nine-point curve, `quiet` preset, `fan_stop_c` (default 50, range 35-65) with its cross-check against the edge target, `min_fan_pct` 35 → 20, stop-aware `sanitize_fan_curve()`, missing envelope keys filled from the defaults, `fan_curve(preset, safety, speed_range)` so the stop zone knows the hardware minimum, and a `custom` profile with no curve now falls back to `balanced` instead of `aggressive`. |
| `engine/cards.py` | Per-card `min_fan_pct` 35 → 20 for the 16 registered cards. The generic envelope stays at 40% on purpose. |
| `engine/profiles.py` | `quiet` added to `CUSTOM_FAN_PRESETS` and as a built-in profile ("Quiet & Cool"); a new custom profile defaults to `balanced`. |
| `engine/tuner.py` | Trials use `fan_curve("balanced", safety)`. |
| `engine/manager.py` | `quality` accepted as a benchmark load fact (24 chars); a pre-1.4.3 saved envelope migrates to the new fan defaults. |
| `native/views/safety.py` | "Fan stop temperature" field, saved with the envelope. |
| `native/views/profiles.py` | Fan-curve picker in the new-profile dialog (stock / quiet / balanced / aggressive, default balanced). Also fixes two key-name bugs in that dialog: it sent `power_cap_pct` where the backend reads `power_limit_pct` (so the power field was silently ignored), and the detail pane read the same missing key. |
| `native/gl_quality.py` | `QUALITY_LEVELS`, `quality_index()`, `quality_name()`, `quality_target_ms()`. |
| `native/gl_widget.py` | `start(duration_s, target_ms)` passes the chosen load level into `StressRun`. |
| `native/views/benchmark.py` | Quality selector, Live readings panel, quality recorded with the result, selectors locked during a run and hidden in fullscreen. |
| `web/app.js`, `web/index.html`, `web/styles.css` | `quiet` in the preset list, fan-stop field in the safety form with client validation, curve preview mirroring the new shape (verified to match the Python curve exactly), render-size selector, live readings line over the render, `min_fan_pct` 20 in the client defaults. |
| `web/benchmark.js` | Render size comes from the run options instead of the fixed 2560x1440 constants. |
| `engine/__init__.py`, `packaging/version_info.txt`, `.github/workflows/windows-build.yml`, `README.md` | Version 1.4.3, and README sections for the curve, the presets, the benchmark panel and the quality setting. `PulseTune.spec` needs no change: it reads `packaging/version_info.txt` rather than carrying a version of its own. |
| `tests/test_safety.py` | The old 6-point/35%-floor assertions replaced with the new shape, plus 9 tests: the stop zone, the quiet offset, aggressive never stopping, the hardware minimum, the 15-point ramp limit, custom-curve floors, the stop/target validation, and envelope key filling. |
| `tests/test_gl_quality.py` | 5 tests for the quality levels and for a run calibrating towards the chosen level. |
| `tests/test_sim_gpu_status.py` | Two tests for the saved-envelope migration. |
| `tests/test_api.py` | Built-in profile list includes `quiet`; the auto-tune test raises the hotspot target to 95 °C so it exercises the search rather than the quieter curve's cooling margin. |

## Verified here

- The new curves are monotonic, unique in temperature, reach `max_fan_pct` at
  `edge_limit_c`, and are identical in Python and in the web preview.
- `sanitize_fan_curve()` keeps 0% below the stop temperature, floors above it,
  and honours a hardware minimum of 30%.
- All 136 tests pass (`python packaging/run_tests.py`).
- The native Benchmark view, the Safety view and the new-profile dialog were
  rendered offscreen and inspected: the Live readings panel shows FPS, edge,
  hotspot, clock, fan, power and elapsed; the Safety view shows min fan 20% and
  fan stop 50 °C; the profile dialog offers the fan curve with Balanced
  selected. In simulation at idle the readings show the fan at 0%, which is the
  fan-stop zone working.

## Needs his machine

- Windows + the AMD driver: whether the card's own fan range allows a real stop
  (the curve asks for 0% and the driver clamps to its minimum if it does not),
  and how the quieter curve actually sounds.
- The auto-tune headroom on real hardware. The simulation model is harsher than
  a real card about fan-versus-temperature, so the real tuner may still find
  clocks with the balanced curve. If it does not, the hotspot target is the knob.
- The exe build (`.github/workflows/windows-build.yml` on the `v1.4.3` tag).
