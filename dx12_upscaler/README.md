# DirectX 12 Upscaler Prototype (RX 6650 XT)

This folder is a prototype upscaler for the AMD Radeon RX 6650 XT. It uses DirectX 12 compute shaders. It includes a benchmark mode.

This is a prototype. It is not a finished product.

## What it does

- Takes a low-resolution rendered frame and upscales it to a higher resolution.
- Uses a spatial upscaler in the style of FSR 1.0: edge-adaptive Lanczos resampling plus a sharpening pass (RCAS).
- Runs the upscaler as a DirectX 12 compute pass.
- Includes a benchmark mode that renders many frames, times each frame, and reports FPS, frame time, and 1% lows.

## Files

- `CMakeLists.txt` - build file for Windows with MSVC and the DirectX 12 SDK.
- `src/main.cpp` - entry point. Parses `--benchmark` and `--frames`.
- `src/upscaler.h` / `src/upscaler.cpp` - DX12 upscaler class.
- `src/benchmark.h` / `src/benchmark.cpp` - benchmark harness.
- `shaders/upscaler.hlsl` - compute shader for the upscale and sharpen pass.
- `sim/upscaler_math.py` - Python reference of the kernel math.
- `sim/benchmark_sim.py` - Python benchmark simulator that runs on Linux.
- `tests/test_upscaler_math.py` (repo root) - tests for the math.

## Build (Windows only)

You need:

- Windows 10 or 11.
- Visual Studio 2022 with the "Desktop development with C++" workload.
- The Windows SDK (includes DirectX 12 headers and the DXC compiler).
- CMake 3.20 or newer.

Build steps:

```
mkdir build
cd build
cmake .. -G "Visual Studio 17 2022" -A x64
cmake --build . --config Release
```

Run:

```
dx12_upscaler.exe --width 1920 --height 1080 --scale 1.5
dx12_upscaler.exe --benchmark --frames 300 --width 1920 --height 1080 --scale 1.5
```

## What is tested

- The kernel math (Lanczos weights, edge detection, RCAS sharpening) is implemented in `sim/upscaler_math.py` and tested by `sim/tests/test_upscaler_math.py`. These tests run on Linux with Python.
- The Python benchmark simulator (`sim/benchmark_sim.py`) runs on Linux and prints frame times and FPS. It uses a model, not real GPU timings.
- The C++ and HLSL source was written to match the DirectX 12 API. It was not compiled here.

## What is not tested

- The C++ and HLSL code was not compiled. This environment has no MSVC, no DirectX 12 SDK, and no DXC shader compiler.
- The prototype was not run on an AMD RX 6650 XT or any Windows PC.
- No real FPS, frame time, or image quality numbers exist. The benchmark simulator numbers are model data.
- Image quality (sharpness, ringing, aliasing) was not measured. No reference images were compared.
- VRAM use, power use, and thermal behavior were not measured.
- The upscaler was not integrated into a game or a rendering pipeline.
- Anti-cheat and driver interaction were not checked.

## Safety

This prototype does not change GPU clocks, voltage, VRAM clocks, or fan speed. It only runs compute shaders. It does not touch the PulseTune tuning path. Use at your own risk.
