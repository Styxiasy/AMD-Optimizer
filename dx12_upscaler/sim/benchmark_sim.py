"""Benchmark simulator for the DX12 upscaler prototype.

Runs on Linux. Uses a model for frame times. Not real GPU timings.
"""

import argparse
import random
import statistics
import time


def simulate_frame(width, height, scale):
    # Model: cost grows with output pixels. Add small noise.
    pixels = width * height * (scale * scale)
    base_ms = pixels / 2_000_000.0  # rough model
    noise = random.uniform(-0.15, 0.15) * base_ms
    return max(0.5, base_ms + noise)


def run(frames, width, height, scale):
    times = []
    for _ in range(frames):
        t0 = time.perf_counter()
        # Simulate work.
        ms = simulate_frame(width, height, scale)
        time.sleep(ms / 1000.0)
        t1 = time.perf_counter()
        times.append((t1 - t0) * 1000.0)
    return times


def report(times):
    frames = len(times)
    avg_ms = statistics.fmean(times)
    mn_ms = min(times)
    mx_ms = max(times)
    s = sorted(times)
    n1 = max(1, int(frames * 0.01))
    slow = s[-n1:]
    p1_ms = sum(slow) / len(slow)
    print(f"Frames:        {frames}")
    print(f"Avg FPS:       {1000.0 / avg_ms:.1f}")
    print(f"Min FPS:       {1000.0 / mx_ms:.1f}")
    print(f"1% low FPS:    {1000.0 / p1_ms:.1f}")
    print(f"Avg frame:     {avg_ms:.2f} ms")
    print(f"Min frame:     {mn_ms:.2f} ms")
    print(f"Max frame:     {mx_ms:.2f} ms")
    print("NOTE: model data, not real GPU timings.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=60)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--scale", type=float, default=1.5)
    args = ap.parse_args()
    times = run(args.frames, args.width, args.height, args.scale)
    report(times)


if __name__ == "__main__":
    main()
