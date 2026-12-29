#pragma once
#include <cstdint>
#include <vector>

struct BenchResult {
    uint32_t frames;
    double   avgFps;
    double   minFps;
    double   p1LowFps;   // 1% low
    double   avgFrameMs;
    double   minFrameMs;
    double   maxFrameMs;
};

class Benchmark {
public:
    // Run `frames` iterations, calling `frameFn` each time. Returns stats.
    BenchResult run(uint32_t frames, void (*frameFn)());

    // Print a human-readable report.
    static void print(const BenchResult& r);
};
