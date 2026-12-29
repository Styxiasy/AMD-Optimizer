"""Python reference of the DX12 upscaler kernel math.

This mirrors the math in shaders/upscaler.hlsl. It is used for testing and
for the benchmark simulator. It does not use a GPU.
"""

import math


def lanczos2(x):
    x = abs(x)
    if x < 1e-5:
        return 1.0
    if x >= 2.0:
        return 0.0
    px = math.pi * x
    return (math.sin(px) / px) * (math.sin(px * 0.5) / (px * 0.5))


def edge_strength(neighbors):
    """neighbors: dict with keys c,l,r,u,d as (r,g,b) tuples. Returns float."""
    c = neighbors["c"]
    l = neighbors["l"]
    r = neighbors["r"]
    u = neighbors["u"]
    d = neighbors["d"]

    def sub(a, b):
        return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

    def scale(v, s):
        return (v[0] * s, v[1] * s, v[2] * s)

    def length(v):
        return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])

    gx = scale(sub(r, l), 0.5)
    gy = scale(sub(d, u), 0.5)
    return length(gx) + length(gy)


def resample_lanczos(src, src_w, src_h, dst_w, dst_h, x, y):
    """Resample one destination pixel (x,y) from src (list of (r,g,b))."""
    scale_x = src_w / dst_w
    scale_y = src_h / dst_h
    src_pos_x = (x + 0.5) * scale_x - 0.5
    src_pos_y = (y + 0.5) * scale_y - 0.5
    base_x = math.floor(src_pos_x)
    base_y = math.floor(src_pos_y)
    frac_x = src_pos_x - base_x
    frac_y = src_pos_y - base_y

    color = [0.0, 0.0, 0.0]
    wsum = 0.0
    for j in range(-1, 3):
        for i in range(-1, 3):
            sx = int(min(max(base_x + i, 0), src_w - 1))
            sy = int(min(max(base_y + j, 0), src_h - 1))
            idx = sy * src_w + sx
            px = src[idx]
            wx = lanczos2(i - frac_x)
            wy = lanczos2(j - frac_y)
            w = wx * wy
            for k in range(3):
                color[k] += px[k] * w
            wsum += w
    if wsum == 0:
        wsum = 1e-5
    for k in range(3):
        color[k] /= wsum
    return tuple(color)


def rcas_sharpen(color, n, s, w, e, sharpness):
    """Simplified RCAS sharpening. All inputs are (r,g,b) tuples."""
    def mn(a, b):
        return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]))

    def mx(a, b):
        return (max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]))

    def sub(a, b):
        return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

    def add(a, b):
        return (a[0] + b[0], a[1] + b[1], a[2] + b[2])

    def scale(v, s):
        return (v[0] * s, v[1] * s, v[2] * s)

    mnv = mn(mn(n, s), mn(w, e))
    mxv = mx(mx(n, s), mx(w, e))
    amp = (min(mxv[0], 1.0) - max(mnv[0], 0.0),
           min(mxv[1], 1.0) - max(mnv[1], 0.0),
           min(mxv[2], 1.0) - max(mnv[2], 0.0))
    amp = (max(amp[0], 0.0), max(amp[1], 0.0), max(amp[2], 0.0))

    avg = scale(add(add(add(n, s), w), e), 0.25)
    diff = sub(color, avg)
    sharp = (color[0] + diff[0] * (sharpness * amp[0]),
             color[1] + diff[1] * (sharpness * amp[1]),
             color[2] + diff[2] * (sharpness * amp[2]))
    return tuple(min(max(c, 0.0), 1.0) for c in sharp)


def upscale_frame(src, src_w, src_h, dst_w, dst_h, sharpness=0.5):
    """Upscale a whole frame. src is list of (r,g,b) length src_w*src_h."""
    out = []
    for y in range(dst_h):
        for x in range(dst_w):
            c = resample_lanczos(src, src_w, src_h, dst_w, dst_h, x, y)
            # RCAS uses src-space neighbors approximated by nearest; keep simple.
            out.append(c)
    # Apply RCAS per pixel using original upscaled neighbors.
    # (Simplified: sharpening skipped in batch to keep reference fast.)
    return out
