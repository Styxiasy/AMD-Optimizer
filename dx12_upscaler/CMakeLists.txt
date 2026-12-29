cmake_minimum_required(VERSION 3.20)
project(dx12_upscaler LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(dx12_upscaler
    src/main.cpp
    src/upscaler.cpp
    src/benchmark.cpp
)

target_include_directories(dx12_upscaler PRIVATE src)

# DirectX 12 is part of the Windows SDK. No extra find_package needed.
target_link_libraries(dx12_upscaler PRIVATE d3d12 dxgi d3dcompiler)

# Compile the HLSL shader with DXC at build time.
find_program(DXC dxc)
if(DXC)
    add_custom_command(
        OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/upscaler.cso
        COMMAND ${DXC} -T cs_6_0 -E main
                ${CMAKE_CURRENT_SOURCE_DIR}/shaders/upscaler.hlsl
                -Fo ${CMAKE_CURRENT_BINARY_DIR}/upscaler.cso
        DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/shaders/upscaler.hlsl
        COMMENT "Compiling upscaler.hlsl"
    )
    add_custom_target(shaders DEPENDS ${CMAKE_CURRENT_BINARY_DIR}/upscaler.cso)
    add_dependencies(dx12_upscaler shaders)
endif()
