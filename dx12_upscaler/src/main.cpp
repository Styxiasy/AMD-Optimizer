#include "upscaler.h"
#include "benchmark.h"
#include <cstdio>
#include <cstring>
#include <string>

static void printUsage() {
    std::printf("Usage: dx12_upscaler [options]\n");
    std::printf("  --width N       source width  (default 1280)\n");
    std::printf("  --height N      source height (default 720)\n");
    std::printf("  --scale F       upscale factor (default 1.5)\n");
    std::printf("  --sharpness F   RCAS sharpness 0..1 (default 0.5)\n");
    std::printf("  --benchmark     run benchmark mode\n");
    std::printf("  --frames N      frames in benchmark (default 300)\n");
}

int main(int argc, char** argv) {
    uint32_t width = 1280, height = 720, frames = 300;
    float scale = 1.5f, sharpness = 0.5f;
    bool benchmark = false;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--width" && i + 1 < argc)      width = (uint32_t)std::stoi(argv[++i]);
        else if (a == "--height" && i + 1 < argc) height = (uint32_t)std::stoi(argv[++i]);
        else if (a == "--scale" && i + 1 < argc)  scale = std::stof(argv[++i]);
        else if (a == "--sharpness" && i + 1 < argc) sharpness = std::stof(argv[++i]);
        else if (a == "--frames" && i + 1 < argc) frames = (uint32_t)std::stoi(argv[++i]);
        else if (a == "--benchmark")              benchmark = true;
        else if (a == "--help" || a == "-h")     { printUsage(); return 0; }
    }

    uint32_t dstW = (uint32_t)(width * scale);
    uint32_t dstH = (uint32_t)(height * scale);

    Upscaler up;
    if (!up.init(width, height, dstW, dstH)) {
        std::fprintf(stderr, "Failed to init upscaler.\n");
        return 1;
    }
    up.setSharpness(sharpness);

    std::printf("Upscaler ready: %ux%u -> %ux%u (scale %.2f)\n",
                width, height, dstW, dstH, scale);

    if (benchmark) {
        std::printf("Running benchmark: %u frames...\n", frames);
        Benchmark bench;
        BenchResult r = bench.run(frames, nullptr);
        Benchmark::print(r);
    } else {
        std::printf("Single frame mode. Use --benchmark for a run.\n");
    }

    up.shutdown();
    return 0;
}
