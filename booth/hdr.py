"""HDR -> standard range (SDR) for phone and HDR10 clips.

iPhones (12 and later) record Dolby Vision HDR by default, which plays as HLG;
HDR10 files use PQ. LED walls and most TVs here show standard range, so these
clips look flat and washed out unless converted:

1. undo the HDR curve (HLG with a 1000-nit display, or PQ in nits),
2. treat 203 nits (ITU-R BT.2408 reference white) as SDR white,
3. convert BT.2020 colours to BT.709,
4. roll off highlights above 75% so everything up to 1000 nits keeps some
   detail (clouds, lamps, sky) instead of clipping to flat white,
5. encode with the BT.1886 display gamma (2.4).

Highlights are compressed using the brightest channel, so hues don't shift.
"""
from __future__ import annotations

import numpy as np

TRC_PQ, TRC_HLG = 16, 18
REF_WHITE = 203.0   # nits that become SDR 100%
HLG_PEAK = 1000.0   # nominal HLG display
KNEE = 0.75         # below this (of SDR white) nothing changes
PEAK = 1000.0 / REF_WHITE  # brightest highlight that still gets its own shade (phones and most HDR10)
_HLG_A, _HLG_B, _HLG_C = 0.17883277, 0.28466892, 0.55991073
_BT2020_TO_709 = np.array([[1.6605, -0.5876, -0.0728],
                           [-0.1246, 1.1329, -0.0083],
                           [-0.0182, -0.1006, 1.1187]], np.float32)
_LUMA_2020 = np.array([0.2627, 0.6780, 0.0593], np.float32)


def is_hdr(trc) -> bool:
    return int(trc or 0) in (TRC_PQ, TRC_HLG)


def kind(trc) -> str:
    return {TRC_PQ: "HDR10 (PQ)", TRC_HLG: "HLG / Dolby Vision"}.get(int(trc or 0), "")


def pq_to_nits(e: np.ndarray) -> np.ndarray:
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    p = np.power(np.clip(e, 0, 1), 1 / m2)
    return 10000.0 * np.power(np.maximum(p - c1, 0) / (c2 - c3 * p), 1 / m1)


def hlg_to_scene(e: np.ndarray) -> np.ndarray:
    """HLG signal -> scene light, 0..1."""
    e = np.clip(e, 0, 1)
    low = e * e / 3.0
    high = (np.exp((e - _HLG_C) / _HLG_A) + _HLG_B) / 12.0
    return np.where(e <= 0.5, low, high)


def rolloff(x: np.ndarray) -> np.ndarray:
    """Identity up to KNEE, then a shoulder (extended Reinhard on the part above
    the knee) that reaches 1 at PEAK with no kink at the knee. Above PEAK: 1."""
    span = 1.0 - KNEE
    u = np.maximum(x - KNEE, 0) / span
    top = (PEAK - KNEE) / span
    y = KNEE + span * np.minimum(u * (1 + u / (top * top)) / (1 + u), 1.0)
    return np.where(x <= KNEE, x, y)


# 16-bit code -> linear light relative to reference white (built once).
_CODES = np.arange(65536, dtype=np.float64) / 65535.0
_LUT = {
    TRC_PQ: (pq_to_nits(_CODES) / REF_WHITE).astype(np.float32),
    TRC_HLG: hlg_to_scene(_CODES).astype(np.float32),
}
# Output gamma through a square-root index keeps shadows smooth without a slow power per pixel.
_OUT_STEPS = 4096
_OUT_LUT = np.clip(np.round(np.power(np.linspace(0, 1, _OUT_STEPS) ** 2, 1 / 2.4) * 255), 0, 255).astype(np.uint8)


_POOL = None


def _pool():
    global _POOL
    if _POOL is None:
        import os
        from concurrent.futures import ThreadPoolExecutor
        _POOL = ThreadPoolExecutor(max_workers=max(1, min(8, os.cpu_count() or 2)), thread_name_prefix="hdr")
    return _POOL


def _band(src: np.ndarray, trc: int, dst: np.ndarray) -> None:
    lin = _LUT[trc][src]
    if trc == TRC_HLG:  # HLG system gamma: scene light -> display light on a 1000-nit screen
        ys = lin @ _LUMA_2020
        np.maximum(ys, 1e-6, out=ys)
        np.power(ys, 0.2, out=ys)
        ys *= HLG_PEAK / REF_WHITE
        lin *= ys[..., None]
    lin = lin @ _BT2020_TO_709.T
    np.maximum(lin, 0, out=lin)
    m = np.maximum(np.maximum(lin[..., 0], lin[..., 1]), lin[..., 2])
    over = m > KNEE
    if over.any():
        mo = m[over]
        scale = np.ones_like(m)
        scale[over] = rolloff(mo) / mo
        lin *= scale[..., None]
    np.minimum(lin, 1.0, out=lin)
    np.sqrt(lin, out=lin)
    lin *= _OUT_STEPS - 1
    lin += 0.5
    dst[...] = _OUT_LUT[lin.astype(np.uint16)]


def tonemap(rgb16: np.ndarray, trc: int) -> np.ndarray:
    """(H, W, 3) uint16 BT.2020 RGB with an HDR curve -> (H, W, 3) uint8 BT.709 SDR.
    Every pixel is independent, so bands of rows run in parallel on all cores."""
    trc = int(trc)
    out = np.empty(rgb16.shape, np.uint8)
    h = rgb16.shape[0]
    step = max(16, -(-h // 16))
    jobs = [_pool().submit(_band, rgb16[y:y + step], trc, out[y:y + step]) for y in range(0, h, step)]
    for j in jobs:
        j.result()
    return out
