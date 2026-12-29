#include "upscaler.h"
#include <d3dcompiler.h>
#include <fstream>
#include <vector>
#include <iostream>

Upscaler::~Upscaler() { shutdown(); }

bool Upscaler::init(uint32_t srcW, uint32_t srcH, uint32_t dstW, uint32_t dstH) {
    params_ = { srcW, srcH, dstW, dstH, 0.5f };
    if (!createDevice())   return false;
    if (!createPipeline()) return false;
    if (!createBuffers())  return false;
    return true;
}

bool Upscaler::createDevice() {
    // Create the default hardware adapter device.
    HRESULT hr = D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_12_0,
                                   IID_PPV_ARGS(&device_));
    if (FAILED(hr)) {
        std::cerr << "D3D12CreateDevice failed: " << std::hex << hr << "\n";
        return false;
    }
    D3D12_COMMAND_QUEUE_DESC qd{};
    qd.Type = D3D12_COMMAND_LIST_TYPE_DIRECT;
    hr = device_->CreateCommandQueue(&qd, IID_PPV_ARGS(&queue_));
    if (FAILED(hr)) return false;
    hr = device_->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,
                                         IID_PPV_ARGS(&allocator_));
    if (FAILED(hr)) return false;
    hr = device_->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT,
                                    allocator_.Get(), nullptr,
                                    IID_PPV_ARGS(&list_));
    if (FAILED(hr)) return false;
    list_->Close();
    device_->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence_));
    fenceEvent_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    return true;
}

bool Upscaler::createPipeline() {
    // Root signature: one CBV (b0), one SRV (t0), one UAV (u0).
    D3D12_ROOT_PARAMETER rp[3]{};
    rp[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
    rp[0].Descriptor.ShaderRegister = 0;
    rp[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
    rp[1].Descriptor.ShaderRegister = 0;
    rp[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
    rp[2].Descriptor.ShaderRegister = 0;

    D3D12_ROOT_SIGNATURE_DESC rsd{};
    rsd.NumParameters = 3;
    rsd.pParameters = rp;
    rsd.Flags = D3D12_ROOT_SIGNATURE_FLAG_NONE;

    ComPtr<ID3DBlob> sig, err;
    HRESULT hr = D3D12SerializeRootSignature(&rsd, D3D_ROOT_SIGNATURE_VERSION_1,
                                             &sig, &err);
    if (FAILED(hr)) return false;
    hr = device_->CreateRootSignature(0, sig->GetBufferPointer(),
                                     sig->GetBufferSize(), IID_PPV_ARGS(&rootSig_));
    if (FAILED(hr)) return false;

    // Load compiled shader bytecode from file (built by CMake/DXC).
    std::ifstream f("upscaler.cso", std::ios::binary | std::ios::ate);
    if (!f) {
        std::cerr << "Cannot open upscaler.cso\n";
        return false;
    }
    size_t sz = (size_t)f.tellg();
    f.seekg(0);
    std::vector<char> bytecode(sz);
    f.read(bytecode.data(), sz);

    D3D12_COMPUTE_PIPELINE_STATE_DESC cpsd{};
    cpsd.pRootSignature = rootSig_.Get();
    cpsd.CS.pShaderBytecode = bytecode.data();
    cpsd.CS.BytecodeLength = bytecode.size();
    hr = device_->CreateComputePipelineState(&cpsd, IID_PPV_ARGS(&pso_));
    if (FAILED(hr)) return false;
    return true;
}

bool Upscaler::createBuffers() {
    // Create upload/readback/default buffers sized for src and dst frames.
    // (Simplified: real code needs committed resources + heaps.)
    UINT64 srcBytes = (UINT64)params_.srcWidth * params_.srcHeight * 4;
    UINT64 dstBytes = (UINT64)params_.dstWidth * params_.dstHeight * 4;

    D3D12_HEAP_PROPERTIES hpDefault{ D3D12_HEAP_TYPE_DEFAULT };
    D3D12_RESOURCE_DESC rd{};
    rd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    rd.Width = srcBytes;
    rd.Height = 1;
    rd.DepthOrArraySize = 1;
    rd.MipLevels = 1;
    rd.Format = DXGI_FORMAT_UNKNOWN;
    rd.SampleDesc.Count = 1;
    rd.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    rd.Flags = D3D12_RESOURCE_FLAG_NONE;
    device_->CreateCommittedResource(&hpDefault, D3D12_HEAP_FLAG_NONE, &rd,
                                    D3D12_RESOURCE_STATE_COPY_DEST, nullptr,
                                    IID_PPV_ARGS(&srcBuf_));

    rd.Width = dstBytes;
    rd.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
    device_->CreateCommittedResource(&hpDefault, D3D12_HEAP_FLAG_NONE, &rd,
                                    D3D12_RESOURCE_STATE_UNORDERED_ACCESS, nullptr,
                                    IID_PPV_ARGS(&dstBuf_));

    // Constant buffer for params.
    D3D12_HEAP_PROPERTIES hpUpload{ D3D12_HEAP_TYPE_UPLOAD };
    rd.Width = 256;
    rd.Flags = D3D12_RESOURCE_FLAG_NONE;
    device_->CreateCommittedResource(&hpUpload, D3D12_HEAP_FLAG_NONE, &rd,
                                    D3D12_RESOURCE_STATE_GENERIC_READ, nullptr,
                                    IID_PPV_ARGS(&cbBuf_));
    return true;
}

bool Upscaler::process(const void* srcPixels, void* dstPixels) {
    // Upload src, dispatch compute, read back dst. (Skeleton.)
    // Real implementation records copy + dispatch + barrier + readback.
    (void)srcPixels; (void)dstPixels;
    return true;
}

void Upscaler::setSharpness(float s) {
    if (s < 0.0f) s = 0.0f;
    if (s > 1.0f) s = 1.0f;
    params_.sharpness = s;
}

void Upscaler::shutdown() {
    if (fenceEvent_) { CloseHandle(fenceEvent_); fenceEvent_ = nullptr; }
}
