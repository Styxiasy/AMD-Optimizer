# AMD Optimizer — PulseTune

**Safe auto-tuner, benchmark, and game launcher for AMD Radeon GPUs.**

**Version 1.4.3** · Local-only · No cloud · No telemetry

PulseTune is a local standalone desktop app that benchmarks your AMD Radeon GPU, searches for the highest safe core clock and power limit under a strict temperature budget, watches thermals with a hard-limit guard, and launches games with the right tuning profile. It opens as a native Qt window (not a browser webview); a web dashboard is also available with `--web`.

It reads real sensors through AMD's official **ADLX** interface on Windows. When ADLX is not available, it runs in a clearly marked **Simulation** mode so the dashboard and logic still work.

**Supports every AMD Radeon GPU.** PulseTune detects the installed card and applies a per-card safe envelope from its built-in card registry (RX 6000, 7000, and 9000 series across RDNA 2/3/4). Cards outside the registry fall back to a conservative generic envelope, so any AMD GPU can be tuned safely. The live backend always clamps to the driver-reported ranges, so no setting can exceed what the hardware and driver allow.

> **Safety first.** Overclocking and tuning are at your own risk. PulseTune applies live settings only (no BIOS flash), never raises voltage above stock, never changes VRAM clocks, and rolls back on a hard thermal limit. The live ADLX path was written against AMD's official `amd-adlx` API and tested with a fake ADLX module. It was not run on Windows AMD hardware while this project was built. Run the read-only smoke test first: `py app.py --smoke-test`.

---

## What's new in v1.4.3

The fan curve was too aggressive. It now has a real fan-stop zone, a gentler ramp, and a quiet preset:

- **The fan stops at idle.** Below the fan-stop temperature (50 °C by default, adjustable in Safety) the fan is off, or at the card's own minimum when it cannot stop. Above it the curve starts at the minimum fan speed. On an idle RX 6650 XT the fan used to sit at 45-58%; it now stops.
- **A gentler ramp.** The curve is nine points instead of six, spread from the fan-stop temperature to the edge hard limit, and no step in the ramp jumps more than 15 points. Balanced at 55 °C is 25% where it used to be 51% at 56 °C.
- **A new Quiet preset:** the fan stays off until 55 °C, 23% at 60 °C, 40% at 73 °C, and 100% at the edge hard limit. Aggressive is now only the thermal guard's curve, and it starts at the minimum fan speed instead of 58% at 45 °C.
- **Minimum fan speed default 35% → 20%**, so a gentle custom curve is no longer floored at 35%: below the fan-stop temperature a custom point can go to zero.
- **The auto-tuner searches with Balanced** instead of Aggressive, so auto-tuning is no longer the loudest thing the app does. Note the trade: a quieter curve runs hotter, so the tuner has less thermal headroom to spend on clocks. It stops at your temperature target and says so rather than pushing past it.
- **Benchmark: everything in one place.** The Benchmark view now shows live FPS, edge and hotspot temperature, core clock, fan speed and power in one panel, and the load itself is a quality setting you pick (Low, Medium, High, Ultra, Extreme) instead of a fixed frame time. The web dashboard gets the same idea as a render-size choice (720p to 4K) plus a live readings line over the render.
- Safety guarantees are unchanged: curves stay monotonic, clamped to the driver's ranges, and still reach the maximum fan speed at the edge hard limit. The guard, the edge/hotspot limits and the emergency profile are untouched.

## What's new in v1.4.2

Making the GPU load real, and the window actually open:

- **The native window now starts.** Three separate bugs stopped it, and the launcher quietly fell back to the browser dashboard instead: `QOpenGLWidget` was imported from `PySide6.QtOpenGL` (it lives in `QtOpenGLWidgets`), the dashboard's history chart shadowed `QWidget.update()` and raised on the first refresh, and the GL widget asked for `QOpenGLVersionProfile.CoreProfile`, which does not exist. If you have been seeing the browser dashboard, that was why.
- **The stress test actually loads the card now.** The old widget drew a 560x320 box with a broken shader: PySide6 does not expose `glShaderSource`, `glGenVertexArrays` or the `GL_*` constants, so nothing was ever compiled or drawn, and the shader itself returned an undefined glow value that multiplied the frame to black. The scene now compiles through Qt's own shader classes, renders at the full size of its view, and scales the work per pixel until a frame takes ~10 ms, so a fast card is pinned instead of finishing instantly.
- **It tells you which renderer it is on.** `GL_RENDERER` and `GL_VENDOR` are shown in the Benchmark view, and on a software renderer (llvmpipe, `opengl32sw`, the Microsoft Basic Render Driver) the stress test refuses to run and says why, instead of reporting an FPS number that describes the CPU.
- **A global OpenGL format is set before `QApplication`:** 3.3 core, depth 24, no multisampling, swap interval 0. Qt no longer gets to pick a format for itself, which is how the app could silently land on the software rasterizer.
- **The auto-tuner no longer needs a browser.** Its built-in load is the same scene, rendered offscreen in the app at 1280x720, so it keeps running whichever view is open and the FPS feed is measured, not simulated.
- **Fullscreen benchmark**, so the stress test can render at the screen's resolution instead of inside a card in the window.
- Results now record the resolution, the per-pixel work, the frame count and the renderer next to the FPS number.

## What's new in v1.4.1

A deep audit of the native desktop UI across every scenario, fixing ten bugs:

- **The native window now always opens.** Previously it only launched when auto-tuning was blocked; now it opens every time (the web dashboard stays as a fallback).
- **Crash fixes** — a missing color key that broke the dashboard chart, and a wrong version attribute that prevented the window from opening.
- **Smoother benchmarks** — the GL widget no longer freezes the UI thread each frame, so measured FPS reflects real GPU throughput.
- **Correct results** — the auto-tune result panel now shows the status, FPS, profile, and message (it read fields the backend never emitted before).
- **Better UX** — the games and profiles lists keep your selection, the tune log only shows new events, and the safety fields no longer overwrite what you type.
- **Smaller exe** — switched from the full `PySide6` meta-package to `PySide6_Essentials`. The app uses only QtCore/QtWidgets/QtGui/QtOpenGL, so the unused WebEngine/Pdf/Addons packages (which added ~160 MB) are gone. The exe is now about **90 MB** instead of ~253 MB.

## Highlights

- **Auto-Tune** searches for the best safe profile: baseline, cooling + power, clock steps, then a stability check under load.
- **Card registry for every AMD Radeon GPU** — per-card safe envelopes for the RX 6000/7000/9000 series (RDNA 2/3/4), with a conservative generic envelope for unlisted cards.
- **Benchmark** with a built-in OpenGL 3.3 shader stress test that runs in the app window; saves the last 12 runs. Orphaned sessions auto-expire so a closed tab can never block a new run.
- **Games** — add any executable, assign a profile and an in-game graphics preset, add notes, scan Steam, launch with the guard running. The previous profile is restored when the game exits.
- **Thermal guard** samples every 0.5 s and resets to stock if a hard limit is hit.
- **Read-only smoke test** verifies the driver path without changing any setting.
- **Simulation mode** works on Linux/macOS and on Windows without ADLX.
- **Hardened, consistent API** — every endpoint answers the same `{"ok": true, "data": ...}` envelope, `DELETE` requires a JSON body, and responses ship a Content-Security-Policy.

## Quick start (Windows)

Requirements:

- 64-bit Windows 10 or 11
- 64-bit Python 3.12–3.14 (`amd-adlx` 1.0.4 needs Python 3.12+)
- AMD Software: Adrenalin driver with the ADLX runtime (included with Radeon drivers)
- An AMD Radeon GPU (the card registry covers the RX 6000/7000/9000 series; other AMD cards use the conservative generic envelope)

```bat
py -m pip install -r requirements.txt
py app.py --smoke-test
py app.py
```

Or double-click `run.bat`. It installs `amd-adlx` if missing, then opens the native desktop window. Use `py app.py --web` for the browser dashboard instead.

### Windows app (single .exe, no Python install needed)

Download `PulseTune.exe` from the [v1.4.3 release](https://github.com/Styxiasy/AMD-Optimizer/releases/tag/v1.4.3) and double-click it. The exe is built on a Windows runner by the [Build Windows app](.github/workflows/windows-build.yml) workflow. It bundles Python 3.12, the native Qt desktop UI, the web dashboard, and the official `amd-adlx` wheel. The standalone exe is about **90 MB** — only the Qt modules the app uses are bundled (via `PySide6_Essentials`), not the full `PySide6` meta-package.

```text
PulseTune.exe                  start the native desktop window
PulseTune.exe --web            start the web dashboard in a browser instead
PulseTune.exe --smoke-test     read-only ADLX check, then exit
PulseTune.exe --mode sim       force simulation mode
```

- Saved state (profiles, games, benchmark history) goes to `%LOCALAPPDATA%\\PulseTune\\data\\state.json`.
- To build the exe yourself on Windows, run `packaging\\build_windows.bat`. It needs 64-bit Python 3.12 and installs PyInstaller.
- The exe is built and checked (tests, version print, read-only smoke test run) on a Windows runner without an AMD GPU. Live tuning on an RX 6650 XT was not tested there. Run `PulseTune.exe --smoke-test` on your card first.

Run `py app.py --smoke-test` before the first tuning session. It checks the live driver path and prints clear hints. It does not start the dashboard and does not change any setting.

In `--web` mode the app runs a local server. Keep the console window open while you use it and press `Ctrl+C` to stop. In native mode the window closes to quit; on shutdown the tuner thread is joined so the factory-reset rollback always completes.

### Simulation mode

On Linux/macOS, or on Windows without `amd-adlx`, PulseTune shows a yellow **SIMULATION** badge. All temperatures, clocks, FPS, and tuning results come from a model. No hardware setting is touched.

Force it with `py app.py --mode sim`. Demand live ADLX only with `py app.py --mode live` (it prints a fallback reason if ADLX cannot start).

The model can simulate any AMD Radeon card so demos and tests reflect a real card's power class, VRAM, and thermal envelope. Point it at one with `--sim-gpu` (or set `PULSETUNE_SIM_GPU`); otherwise it falls back to the RX 6650 XT reference card:

```text
py app.py --mode sim --sim-gpu "AMD Radeon RX 7900 XTX"
```

Useful options:

```text
py app.py --smoke-test          read-only ADLX check, then exit
py app.py --web                 use the browser dashboard instead of the native window
py app.py --port 3010
py app.py --host 0.0.0.0 --no-browser
py app.py --data-dir D:\PulseTuneData
py app.py --mode sim --sim-gpu "AMD Radeon RX 7900 XTX"
```

## Read-only hardware smoke test

Run it on Windows before any tuning. Use the Safety page button or `py app.py --smoke-test`.

It starts ADLX, reads the GPU name, checks driver support, reads a few sensor samples, and stops ADLX. It prints one line per check with a hint on failure or warning.

It checks:

- ADLX startup and version, and the installed `amd-adlx` package version.
- GPU name, device ID, and VRAM.
- Tuning and sensor monitoring services.
- Core clock and power limit support (needed for auto-tune).
- Voltage and fan curve support (optional; a warning means profiles skip that control).
- Edge temperature, hotspot, clock, power, fan, and FPS sensors.
- Whether the card is at factory settings (read with `IsAtFactory`).
- A read-only guarantee line: it called no reset, tuning setter, or fan setter.

It never calls `ResetToFactory`, `SetGPUMaxFrequency`, `SetGPUVoltage`, `SetPowerLimit`, `SetFanTuningStates`, `SetTemperature`, or `SetFanSpeed`. It uses only `Initialize`/`Terminate` and read-only `Get*`/`Is*` calls.

Exit code `0` for PASS or WARN, `1` for FAIL. The Safety page shows the same report. In Simulation mode the report is marked SIMULATED and no hardware is read.

### When a live driver call fails

PulseTune treats each ADLX call as fallible:

- Missing methods and rejected result codes become a clear error with the call name, the result name (for example `ADLX_FAIL` or `ADLX_NOT_SUPPORTED`), and a hint.
- Profiles are checked before any write. If a required control is missing, the profile is rejected and no setting is changed.
- If a write fails after a reset, PulseTune tries to reset to factory again and says if that rollback also failed.
- If sensors fail three times in a row in live mode, PulseTune restores factory settings and blocks tuning until readings return. If the reset fails, tuning stays blocked until a factory reset works.
- If the startup factory reset fails, tuning is blocked with the driver error shown. Press **Reset to stock** or reset tuning in AMD Software: Adrenalin.

## What it does

### Dashboard

- Edge and hotspot temperature gauges against your target and hard limit.
- FPS, core clock, board power, and fan speed.
- One-minute chart for temperatures, clock, or power.
- Active tuning profile, current workload, and safety-envelope status.

### Auto-Tune

The tuner searches for the best safe profile in this order:

1. Measure a factory baseline.
2. Apply an active cooling curve and the highest allowed power limit. If that reaches the temperature target, try lower power levels.
3. Raise the core clock in even steps (a card-appropriate step, e.g. 50 MHz on the 6650 XT) while FPS improves and temperatures stay under both targets.
4. Apply the best passing profile, then run a short **stability check under load** (up to 8 seconds, or 0.75 of a test window on the live path, minimum 4 seconds).
5. Save the profile only if the stability check passes. The check fails and restores the previous safe profile if:
   - average FPS drops by 3% or more below the best trial,
   - FPS readings are lost during the check, or
   - temperature gets within 2 °C of the edge hard limit or within 3 °C of the hotspot hard limit (or reaches a hard limit).

If restoring the previous profile fails, PulseTune resets to factory settings and says so. If that reset also fails, it reports the failure and blocks tuning. On a hard-limit hit during the search, the run stops and restores factory settings.

What it **does not** change: voltage stays at stock, VRAM stays at stock, and no BIOS/firmware is written.

Test windows: **Quick 8s**, **Standard 12s**, or **Thorough 20s** per candidate. A run usually needs 5–9 windows. On a real card, longer windows give better thermal accuracy.

By default the tuner renders its own GPU load: the same stress scene, offscreen at 1280x720, inside the app, and it tunes against the FPS it measures. No browser is involved. Turn the load off to tune against a game you launched separately; in live mode the tuner then reads FPS from AMD ADLX (with no game, it falls back to clock headroom only). In `--web` mode the load is the WebGL2 canvas in the page, as before.

### Benchmark

- Native OpenGL 3.3 stress test in the app window, with 15s, 30s, or 60s runs and an optional fullscreen mode.
- The view shows which renderer it is on (`GL_RENDERER`, `GL_VENDOR`, the GL version and whether vsync is off). On a software renderer the test refuses to run and explains why.
- The frame is rendered at the full size of the view, in device pixels, and the per-pixel work is calibrated at the start of each run so a frame takes roughly 10 ms. A faster card gets more work per pixel, so it is genuinely pinned rather than idling through a tiny drawing.
- Measures achieved FPS (GPU-synchronised per frame, so not VSync-capped), average FPS, 1% low, average temperature, peak hotspot, average clock, power, and fan speed.
- Saves the last 12 runs with the active profile name, the resolution, the per-pixel work, the frame count and the renderer.
- A benchmark session whose client leaves is auto-expired after a grace window, so a closed window can never block a new benchmark.

In Simulation mode, FPS and sensors come from the model. On Windows with ADLX, the same scene loads the real GPU and sensors come from the driver.

### Games

- Add any game executable with optional launch arguments, a GPU tuning profile, an in-game starting preset, and per-game notes. Use Edit to change them later.
- **Scan Steam** reads local Steam libraries and adds games with a clear main executable. (A few Steam games must be started from Steam itself; PulseTune still applies the profile first if you launch that way.)
- **Launch** applies the game's profile, starts the process, and keeps the thermal guard running while PulseTune stays open.
- On launch failure, the previous profile is restored.
- When the launched game exits, the profile that was active before launch is restored, completing the launch transaction.
- The Games view also lists in-game starting tips for 1080p, 1440p, ray tracing, and stutter control, scaled to the card's VRAM.

PulseTune does **not** edit in-game graphics option files or game settings. The per-game **profile** controls GPU tuning; the preset is a starting point for the game's own menu. Each game card shows the preset settings, tips, and your notes.

### Profiles

- **Safe Stock:** factory tuning and fan control.
- **Balanced Cool:** factory clocks and power with a smoother fan curve that stops the fan below 50 °C.
- **Quiet & Cool:** the quietest curve, with the fan off until 55 °C.
- **Max Power, Fan Safe:** your full power ceiling plus an active cooling curve, with clocks at stock.
- **Auto-Tuned · Max Safe:** saved by the tuner.
- **Custom profiles:** core clock offset, power limit (−15% to your ceiling), undervolt up to −100 mV, and stock/quiet/balanced/aggressive fan curve. Every value is clamped again when applied.

### Safety

The default envelope is per-card: PulseTune's card registry assigns each known
AMD Radeon GPU a safe envelope tuned to its thermal and power class. The
example below is the RX 6650 XT reference envelope; other cards scale
proportionally (the power ceiling is a percentage of the card's real board
power, read from the driver).

```text
RX 6650 XT reference: 180 W typical board power, AMD absolute hotspot limit about 110 °C

Default PulseTune envelope (RX 6650 XT):
  Edge target / hard limit:      78 °C / 85 °C
  Hotspot target / hard limit:   90 °C / 100 °C
  Power ceiling above factory:   +10% (max 198 W)
  Core clock ceiling above stock: +8% (about +210 MHz, in 50 MHz steps)
  Fan curve:                     stops below 50 °C, 20% minimum above it,
                                 100% at the edge hard limit
  Voltage:                       stock or lower, never above stock
  VRAM clock:                    unchanged
```

For cards outside the registry, PulseTune uses a conservative generic
envelope (lower power and clock caps) and warns in the smoke test, so an
unknown GPU is never pushed near its limits.

The **thermal guard** samples every 0.5 seconds while PulseTune is open:

- At a hard limit, it applies emergency cooling: power −10%, aggressive fan curve, stock clocks.
- If the hard limit stays on for about 2.5 more seconds, it resets to factory settings and keeps them.
- After 6 cool seconds below the target, it restores the profile that was active before the guard acted.

The tuner pauses the guard while it runs and performs its own per-sample hard-limit checks. A hard-limit hit stops the run and resets to stock.

If the GPU load stops sending FPS during the stability check (the load cannot start, or the context is lost), the check fails safely and restores the previous profile. Cancelling auto-tune restores the previous profile (or factory settings if that restore fails).

Tuning through ADLX is **live only**. A reboot returns the card to stock. Closing PulseTune also stops the guard and the benchmark load.

## Accuracy notes and limits

- **Silicon differs.** A +200 MHz result on one RX 6650 XT can be unstable on another. Always run the automatic validation and a real game session before keeping a profile.
- **Fan support differs by board.** If manual fan tuning is missing or rejected, the profile still applies power/clock changes and shows a warning; stock fan control remains. The smoke test shows it as an optional warning.
- **Hotspot may be missing.** Some driver versions do not expose hotspot. The tuner then uses edge temperature only. The smoke test warns about this.
- **Run the smoke test first.** It verifies the exact driver calls on your PC before a profile or auto-tune run can write anything.
- **FPS source.** With the built-in load, FPS is the achieved frame rate the app measured itself: the native widget for a benchmark, the offscreen load for auto-tune (the browser canvas in `--web` mode). When tuning against a separately launched game, FPS comes from `ADLX GetCurrentFPS`; not every game reports it.
- **Software OpenGL is refused.** If the driver exposes only a software renderer, PulseTune will not report a GPU number at all. That usually means a missing or broken OpenGL component in the AMD driver, or a remote-desktop/virtual-machine session in the way.
- **Close the game before a normal auto-tune** when using the built-in load. Two GPU loads make the result noisy.
- **Simulation numbers are not measurements.** They are only for preview and tests.
- No anti-cheat bypass is included. PulseTune interacts with the AMD driver, not game processes, but check each game's rules for third-party tools.

## Documentation

- [RX 6650 XT tuning guide](docs/rx-6650-xt-tuning-guide.md)

## Development

The dashboard and backend use only the Python standard library; `amd-adlx` is optional and only needed for live hardware control on Windows.

```text
.
  app.py                  Entry point (HTTP server + browser open)
  PulseTune.spec          PyInstaller build file for the Windows exe
  requirements.txt        ADLX wheel + PySide6_Essentials (Qt) on Windows x64
  run.bat                 Windows helper
  packaging/
    build_windows.bat     One-step build: tests, then dist\\PulseTune.exe
    run_tests.py          Test runner (skips the non-Windows-only test on Windows)
    pulsetune.ico         App icon
    version_info.txt      Windows version resource
  .github/workflows/
    windows-build.yml     Builds PulseTune.exe on Windows and attaches it to the release
  engine/
    __init__.py           Single source of truth for the app version
    cards.py              AMD GPU card registry and safe-envelope resolution
    safety.py             Limits, fan curves, profile clamping, shared interpolation
    profiles.py           Built-in and saved profiles
    game_presets.py       VRAM-aware in-game starting presets
    guard.py              Thermal guard state machine
    adlx_live.py          Hardened ADLX backend, diagnostics, read-only smoke test
    providers.py          Provider factory, simulation backend, live re-exports
    tuner.py              Safe clock/power search + stability check and rollback
    manager.py            App state, benchmark, games, guard actions
    server.py             Local HTTP API and static files
    store.py              Atomic JSON persistence
    steam.py              Steam library scanner
  web/
    index.html            Dashboard shell
    styles.css            Dark cockpit styling
    app.js                State, charts, forms, benchmark wiring
    benchmark.js          WebGL2 GPU load and FPS measurement (--web only)
  native/
    app.py                Native entry point: installs the OpenGL format, opens the window
    main_window.py        Sidebar, stacked views, fullscreen benchmark, status poller
    gl_shader.py          The stress scene (GLSL 330 core)
    gl_renderer.py        Shader program, vertex array, uniform binding, renderer strings
    gl_quality.py         Software-renderer detection, work calibration, frame accounting
    gl_widget.py          On-screen QOpenGLWidget stress test and FPS measurement
    gpu_load.py           Offscreen load that feeds the auto-tuner
    gl_enums.py           The GL enum values PySide6 does not expose
    theme.py              Qt stylesheet and colours
    views/                Dashboard, Tune, Benchmark, Games, Profiles, Safety
  dx12_upscaler/          DirectX 12 upscaler prototype (source + Python reference)
  tests/                  121 unit, API, and fake-ADLX tests
  docs/                   Tuning guide
  data/                   state.json is created here at runtime (ignored)
```

Run tests:

```bash
python3 -m unittest discover -s tests -v
```

On Windows, `py packaging\\run_tests.py` runs the same suite and skips the one test that checks the non-Windows ADLX message.

API summary (JSON; mutations answer `{"ok": true, "data": ...}`):

```text
GET    /api/status
POST   /api/profiles              create custom profile
POST   /api/profiles/apply        {"id": "..."}
POST   /api/profiles/reset
DELETE /api/profiles/<id>
POST   /api/safety                partial or full safety object
POST   /api/tune/start            {"step_seconds": 12, "use_builtin_load": true}
POST   /api/tune/cancel
POST   /api/smoke-test            read-only hardware check report
POST   /api/benchmark/start       {"duration_s": 30}
POST   /api/benchmark/feed        {"session_id": "...", "fps": 104.2}
POST   /api/benchmark/finish      {"session_id": "...", "samples": [...], "duration_s": 30}
POST   /api/benchmark/cancel
POST   /api/games                 {"name", "path", "args", "profile_id", "graphics_preset", "notes"}
PATCH  /api/games/<id>            same fields, all optional
DELETE /api/games/<id>
POST   /api/games/<id>/launch
POST   /api/games/scan/steam
```

Data is stored in `data/state.json` (for the single-file exe: `%LOCALAPPDATA%\\PulseTune\\data\\state.json`). Delete that file to reset profiles, games, safety settings, and benchmark history.

## License

PulseTune is independent and not affiliated with AMD. AMD ADLX / `amd-adlx` is used for the official sensor and tuning interface. Use at your own risk. See the repository for terms.
