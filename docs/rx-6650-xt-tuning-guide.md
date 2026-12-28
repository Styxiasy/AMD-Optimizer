# RX 6650 XT Tuning Guide (PulseTune)

This guide is for the AMD Radeon RX 6650 XT with PulseTune. It covers driver setup, the 8 GB VRAM limit, overlay and frame-rate settings, and what to expect from games that support FSR or DLSS.

## 1. Driver advice

- Install **AMD Software: Adrenalin** from AMD's site. The RX 6650 XT driver includes the ADLX runtime that PulseTune reads.
- Keep Adrenalin updated. PulseTune relies on its ADLX calls. Old drivers can hide tuning or sensor controls.
- Close other GPU tuning tools (MSI Afterburner, RivaTuner, vendor tools) before you run PulseTune. They fight over the driver.
- Run the read-only smoke test first: `py app.py --smoke-test`. It checks ADLX startup, GPU name, VRAM, sensors, and support for core clock and power tuning. It changes nothing.
- If the smoke test fails, update Adrenalin, restart Windows, and run the smoke test again.
- On a card without ADLX (Linux, macOS, or Windows without the driver), PulseTune runs in Simulation mode. All numbers are model data. No hardware changes happen.

## 2. 8 GB VRAM limits

The RX 6650 XT has 8 GB of VRAM. Leave a margin so the card does not run out.

- Keep VRAM use under about 7 GB at 1080p and under about 7.2 GB at 1440p.
- Close browser tabs, Discord overlays, and other apps before a long session.
- Lower shadows, fog, and reflections before you lower textures. Textures use VRAM well on this card.
- Watch the VRAM readout in the PulseTune dashboard. If it climbs past the budget, drop texture quality or close apps.
- Do not raise the VRAM clock. PulseTune never changes VRAM clocks. Leave them at stock.

## 3. Overlay settings

Use one overlay. Two overlays fight and add stutter.

- Turn on FreeSync on the monitor and in Adrenalin.
- Cap FPS 2 to 3 below your refresh rate (for example, 141 for 144 Hz). This reduces stutter and heat.
- Turn off VSync in the game when you use an FPS cap plus FreeSync.
- Turn off motion blur, depth of field, and high-cost post-processing for competitive play.
- Use the built-in PulseTune benchmark or the game's own FPS counter. Do not stack RivaTuner and Adrenalin overlays.
- Keep the Windows game on an SSD to cut hitching.

## 4. What to expect in games that support FSR or DLSS

The RX 6650 XT is an AMD card. It supports FSR well. It does not support DLSS.

- **FSR** (FidelityFX Super Resolution) runs on AMD cards. Use FSR Quality first. Drop to FSR Balanced only in heavy scenes.
- **DLSS** (NVIDIA Deep Learning Super Sampling) needs an NVIDIA GPU. It will not run on the RX 6650 XT. If a game offers only DLSS, use FSR instead, or run at native resolution.
- **Ray tracing** is limited on this card. Use it only at 1080p with FSR Quality and a light RT preset. If FPS drops below about 50, turn ray tracing off.
- **Frame rate targets:** aim for steady frame times, not peak FPS. Cap FPS just below the refresh rate.
- **VRAM with upscaling:** FSR adds some VRAM use. Keep the budget under 7.2 GB.
- **PulseTune profiles:** assign a GPU profile per game. The profile controls core clock, power, and fan curve. The in-game preset is a starting point for the game's own menu. PulseTune does not edit game files or in-game options.

## 5. Safety rules PulseTune follows

- Voltage never goes above stock. It can only go down (undervolt up to -100 mV).
- VRAM clock stays at stock.
- No BIOS or firmware is written.
- Tuning is live only. A reboot returns the card to stock.
- The thermal guard samples every 0.5 seconds. At a hard limit it cuts power and raises fan speed. If the limit holds, it resets to factory settings.
- Auto-tune restores the previous profile if FPS drops or temperatures approach the limits.

## 6. Quick checklist before a session

1. Run `py app.py --smoke-test` and confirm PASS or WARN.
2. Close other GPU tools and browser tabs.
3. Pick a profile (Safe Stock, Balanced Cool, or Auto-Tuned).
4. Set the game's graphics from the RX 6650 XT preset in PulseTune.
5. Enable FreeSync and cap FPS 2-3 below the refresh rate.
6. Keep VRAM under the budget.
7. Watch temperatures in the dashboard.

Use at your own risk. PulseTune is not affiliated with AMD.
