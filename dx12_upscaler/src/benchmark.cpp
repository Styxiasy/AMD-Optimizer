#include "benchmark.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <numeric>

BenchResult Benchmark::run(uint32_t frames, void (*frameFn)()) {
    BenchResult r{};
    r.frames = frames;
    std::vector<double> times;
    times.reserve(frames);

    for (uint32_t i = 0; i < frames; ++i) {
        auto t0 = std::chrono::high_resolution_clock::now();
        if (frameFn) frameFn();
        auto t1 = std::chrono::high_resolution_clock::now();
        double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        times.push_back(ms);
    }

    double sum = std::accumulate(times.begin(), times.end(), 0.0);
    r.avgFrameMs = sum / (double)frames;
    r.minFrameMs = *std::min_element(times.begin(), times.end());
    r.maxFrameMs = *std::max_element(times.begin(), times.end());
    r.avgFps = 1000.0 / r.avgFrameMs;

    std::vector<double> sorted = times;
    std::sort(sorted.begin(), sorted.end());
    // 1% low: average of the slowest 1% of frames.
    size_t n1 = (size_t)(frames * 0.01);
    if (n1 < 1) n1 = 1;
    double slowSum = 0.0;
    for (size_t i = frames - n1; i < frames; ++i) slowSum += sorted[i];
    double slowAvgMs = slowSum / (double)n1;
    r.p1LowFps = 1000.0 / slowAvgMs;
    r.minFps = 1000.0 / r.maxFrameMs;
    return r;
}

void Benchmark::print(const BenchResult& r) {
    std::printf("Frames:        %u\n", r.frames);
    std::printf("Avg FPS:       %.1f\n", r.avgFps);
    std::printf("Min FPS:       %.1f\n", r.minFps);
    std::printf("1%% low FPS:    %.1f\n", r.p1LowFps);
    std::printf("Avg frame:     %.2f ms\n", r.avgFrameMs);
    std::printf("Min frame:     %.2f ms\n", r.minFrameMs);
    std::printf("Max frame:     %.2f ms\n", r.maxFrameMs);
}
