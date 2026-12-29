#pragma once
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>
#include <cstdint>

using Microsoft::WRL::ComPtr;

struct UpscalerParams {
    uint32_t srcWidth;
    uint32_t srcHeight;
    uint32_t dstWidth;
    uint32_t dstHeight;
    float    sharpness; // 0.0 to 1.0
};

class Upscaler {
public:
    Upscaler() = default;
    ~Upscaler();

    // Create device, command queue, and the compute pipeline.
    bool init(uint32_t srcW, uint32_t srcH, uint32_t dstW, uint32_t dstH);

    // Upload a low-res frame, run the compute pass, read back the high-res frame.
    bool process(const void* srcPixels, void* dstPixels);

    // Change sharpness at runtime.
    void setSharpness(float s);

    void shutdown();

private:
    bool createDevice();
    bool createPipeline();
    bool createBuffers();

    ComPtr<ID3D12Device>              device_;
    ComPtr<ID3D12CommandQueue>        queue_;
    ComPtr<ID3D12CommandAllocator>   allocator_;
    ComPtr<ID3D12GraphicsCommandList> list_;
    ComPtr<ID3D12RootSignature>       rootSig_;
    ComPtr<ID3D12PipelineState>       pso_;
    ComPtr<ID3D12Resource>            srcBuf_;
    ComPtr<ID3D12Resource>            dstBuf_;
    ComPtr<ID3D12Resource>            cbBuf_;
    ComPtr<ID3D12DescriptorHeap>      srvHeap_;
    ComPtr<ID3D12Fence>              fence_;
    HANDLE                            fenceEvent_ = nullptr;
    uint64_t                          fenceValue_ = 0;

    UpscalerParams params_{};
};
