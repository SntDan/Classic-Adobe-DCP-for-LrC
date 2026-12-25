"""Clean-room TIFF/DNG DCP reader/writer, DNG simulator, and XMP LookTable decoder."""

from __future__ import annotations

import math
import re
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

# TIFF/DNG Tag IDs used in Camera Profiles
TAG_UNIQUE_CAMERA_MODEL = 50708
TAG_COLOR_MATRIX_1 = 50721
TAG_COLOR_MATRIX_2 = 50722
TAG_CALIBRATION_ILLUMINANT_1 = 50778
TAG_CALIBRATION_ILLUMINANT_2 = 50779
TAG_PROFILE_CALIBRATION_SIGNATURE = 50932
TAG_PROFILE_NAME = 50936
TAG_PROFILE_HUE_SAT_MAP_DIMS = 50937
TAG_PROFILE_HUE_SAT_MAP_DATA_1 = 50938
TAG_PROFILE_HUE_SAT_MAP_DATA_2 = 50939
TAG_PROFILE_TONE_CURVE = 50940
TAG_PROFILE_EMBED_POLICY = 50941
TAG_PROFILE_COPYRIGHT = 50942
TAG_FORWARD_MATRIX_1 = 50964
TAG_FORWARD_MATRIX_2 = 50965
TAG_PROFILE_LOOK_TABLE_DIMS = 50981
TAG_PROFILE_LOOK_TABLE_DATA = 50982
TAG_PROFILE_HUE_SAT_MAP_ENCODING = 51107
TAG_PROFILE_LOOK_TABLE_ENCODING = 51108
TAG_BASELINE_EXPOSURE_OFFSET = 51109
TAG_DEFAULT_BLACK_RENDER = 51110

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_TYPE_FMT = {1: "B", 3: "H", 4: "I", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d"}

# DNG SDK D50 PCS chromaticity & tristimulus
D50_XY: tuple[float, float] = (0.3457, 0.3585)
D50_XYZ = np.array(
    [D50_XY[0] / D50_XY[1], 1.0, (1.0 - D50_XY[0] - D50_XY[1]) / D50_XY[1]],
    dtype=np.float64,
)
XYZ_D65 = np.array([0.95047, 1.0, 1.08883], dtype=np.float64)

PROPHOTO_TO_XYZ_SDK = np.array(
    [
        [0.7977, 0.1352, 0.0313],
        [0.2880, 0.7119, 0.0001],
        [0.0000, 0.0000, 0.8249],
    ],
    dtype=np.float64,
)
XYZ_TO_PROPHOTO_SDK = np.linalg.inv(PROPHOTO_TO_XYZ_SDK)

BRADFORD = np.array(
    [
        [0.8951, 0.2664, -0.1614],
        [-0.7502, 1.7135, 0.0367],
        [0.0389, -0.0685, 1.0296],
    ],
    dtype=np.float64,
)
BRADFORD_INV = np.linalg.inv(BRADFORD)

SRGB_TO_XYZ_D65 = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
XYZ_D65_TO_SRGB = np.linalg.inv(SRGB_TO_XYZ_D65)

ILLUM_TEMP_SDK: dict[int, float] = {
    1: 5500.0,
    2: 4150.0,
    3: 2850.0,
    4: 5500.0,
    9: 5500.0,
    10: 6500.0,
    11: 7500.0,
    12: 6400.0,
    13: 5050.0,
    14: 4150.0,
    15: 3525.0,
    16: 2900.0,
    17: 2850.0,
    18: 5500.0,
    19: 6500.0,
    20: 5500.0,
    21: 6500.0,
    22: 7500.0,
    23: 5000.0,
    24: 3200.0,
}

ILLUM_TEMP_CIE: dict[int, float] = {
    17: 2856.0,
    18: 4874.0,
    19: 6774.0,
    20: 5503.0,
    21: 6504.0,
    22: 7504.0,
    23: 5003.0,
    24: 3200.0,
}

ROBERTSON_TABLE = np.array(
    [
        [0.0, 0.18006, 0.26352, -0.24341],
        [10.0, 0.18066, 0.26589, -0.25479],
        [20.0, 0.18133, 0.26846, -0.26876],
        [30.0, 0.18208, 0.27119, -0.28539],
        [40.0, 0.18293, 0.27407, -0.30470],
        [50.0, 0.18388, 0.27709, -0.32675],
        [60.0, 0.18494, 0.28021, -0.35156],
        [70.0, 0.18611, 0.28342, -0.37915],
        [80.0, 0.18740, 0.28668, -0.40955],
        [90.0, 0.18880, 0.28997, -0.44278],
        [100.0, 0.19032, 0.29326, -0.47888],
        [125.0, 0.19462, 0.30141, -0.58204],
        [150.0, 0.19962, 0.30921, -0.70471],
        [175.0, 0.20525, 0.31647, -0.84901],
        [200.0, 0.21142, 0.32312, -1.01820],
        [225.0, 0.21807, 0.32909, -1.21680],
        [250.0, 0.22511, 0.33439, -1.45120],
        [275.0, 0.23247, 0.33904, -1.72980],
        [300.0, 0.24010, 0.34308, -2.06370],
        [325.0, 0.24702, 0.34655, -2.46810],
        [350.0, 0.25591, 0.34951, -2.96410],
        [375.0, 0.26400, 0.35200, -3.58140],
        [400.0, 0.27218, 0.35407, -4.36330],
        [425.0, 0.28039, 0.35577, -5.37620],
        [450.0, 0.28863, 0.35714, -6.72620],
        [475.0, 0.29685, 0.35823, -8.59550],
        [500.0, 0.30505, 0.35907, -11.3240],
        [525.0, 0.31320, 0.35968, -15.6280],
        [550.0, 0.32129, 0.36011, -23.3250],
        [575.0, 0.32931, 0.36038, -40.7700],
        [600.0, 0.33724, 0.36051, -116.450],
    ],
    dtype=np.float64,
)

# Adobe Camera Raw XMP Base85 alphabet (LSB-first uint32 packing)
ACR_XMP_BASE85_ALPHABET = (
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    ".-:+=^!/*?`'|()[]{}@%$#"
)


def cat_bradford(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Bradford chromatic adaptation matrix from src XYZ to dst XYZ."""
    s = BRADFORD @ np.asarray(src, dtype=np.float64)
    d = BRADFORD @ np.asarray(dst, dtype=np.float64)
    ratio = np.where(np.abs(s) > 1e-12, d / np.where(np.abs(s) > 1e-12, s, 1.0), 10.0)
    return BRADFORD_INV @ np.diag(np.clip(ratio, 0.1, 10.0)) @ BRADFORD


def xy_to_xyz(xy: tuple[float, float] | np.ndarray) -> np.ndarray:
    x = min(max(float(xy[0]), 1e-6), 0.999999)
    y = min(max(float(xy[1]), 1e-6), 0.999999)
    if x + y > 0.999999:
        k = 0.999999 / (x + y)
        x, y = x * k, y * k
    return np.array([x / y, 1.0, (1.0 - x - y) / y], dtype=np.float64)


def xyz_to_xy(xyz: np.ndarray) -> tuple[float, float]:
    t = float(np.sum(xyz))
    if t <= 0.0:
        return D50_XY
    return float(xyz[0] / t), float(xyz[1] / t)


def xy_to_temp_tint_dng(xy: tuple[float, float]) -> tuple[float, float]:
    x, y = float(xy[0]), float(xy[1])
    den = 1.5 - x + 6.0 * y
    u = 2.0 * x / den
    v = 3.0 * y / den
    last_dt = last_du = last_dv = 0.0
    for i in range(1, 31):
        du = 1.0
        dv = float(ROBERTSON_TABLE[i, 3])
        ln = math.hypot(du, dv)
        du /= ln
        dv /= ln
        uu = u - float(ROBERTSON_TABLE[i, 1])
        vv = v - float(ROBERTSON_TABLE[i, 2])
        dt = -uu * dv + vv * du
        if dt <= 0.0 or i == 30:
            if dt > 0.0:
                dt = 0.0
            dt = -dt
            f = 0.0 if i == 1 else dt / (last_dt + dt)
            mired = ROBERTSON_TABLE[i - 1, 0] * f + ROBERTSON_TABLE[i, 0] * (1.0 - f)
            temp = 1.0e6 / mired if mired > 1e-9 else 50000.0
            uu = u - (ROBERTSON_TABLE[i - 1, 1] * f + ROBERTSON_TABLE[i, 1] * (1.0 - f))
            vv = v - (ROBERTSON_TABLE[i - 1, 2] * f + ROBERTSON_TABLE[i, 2] * (1.0 - f))
            du = du * (1.0 - f) + last_du * f
            dv = dv * (1.0 - f) + last_dv * f
            ln2 = math.hypot(du, dv)
            du /= ln2
            dv /= ln2
            return float(temp), float((uu * du + vv * dv) * (-3000.0))
        last_dt, last_du, last_dv = dt, du, dv
    return 5000.0, 0.0


def temp_tint_to_xy_dng(temp: float, tint: float = 0.0) -> tuple[float, float]:
    r = 1.0e6 / max(float(temp), 1667.0)
    offset = float(tint) / (-3000.0)
    for i in range(30):
        if r < ROBERTSON_TABLE[i + 1, 0] or i == 29:
            f = (ROBERTSON_TABLE[i + 1, 0] - r) / (
                ROBERTSON_TABLE[i + 1, 0] - ROBERTSON_TABLE[i, 0]
            )
            u = ROBERTSON_TABLE[i, 1] * f + ROBERTSON_TABLE[i + 1, 1] * (1.0 - f)
            v = ROBERTSON_TABLE[i, 2] * f + ROBERTSON_TABLE[i + 1, 2] * (1.0 - f)
            v1 = float(ROBERTSON_TABLE[i, 3])
            v2 = float(ROBERTSON_TABLE[i + 1, 3])
            l1, l2 = math.hypot(1.0, v1), math.hypot(1.0, v2)
            uu3 = (1.0 / l1) * f + (1.0 / l2) * (1.0 - f)
            vv3 = (v1 / l1) * f + (v2 / l2) * (1.0 - f)
            l3 = math.hypot(uu3, vv3)
            u += (uu3 / l3) * offset
            v += (vv3 / l3) * offset
            d = float(u - 4.0 * v + 2.0)
            return float(1.5 * u / d), float(v / d)
    return D50_XY


def srgb_encode(x: np.ndarray) -> np.ndarray:
    c = np.maximum(np.asarray(x, dtype=np.float64), 0.0)
    return np.where(
        c <= 0.0031308,
        c * 12.92,
        1.055 * np.power(np.maximum(c, 0.0031308), 1.0 / 2.4) - 0.055,
    )


def srgb_decode(y: np.ndarray) -> np.ndarray:
    c = np.maximum(np.asarray(y, dtype=np.float64), 0.0)
    thr = 0.0031308 * 12.92
    return np.where(
        c <= thr,
        c / 12.92,
        np.power((np.maximum(c, thr) + 0.055) / 1.055, 2.4),
    )


def xyz_d50_to_lab(xyz: np.ndarray) -> np.ndarray:
    rel = np.maximum(xyz, 0.0) / D50_XYZ
    f = np.where(rel > (6.0 / 29.0) ** 3, np.cbrt(rel), rel / (3.0 * (6.0 / 29.0) ** 2) + 4.0 / 29.0)
    return np.column_stack([116.0 * f[..., 1] - 16.0, 500.0 * (f[..., 0] - f[..., 1]), 200.0 * (f[..., 1] - f[..., 2])])


def prophoto_linear_to_lab(pp: np.ndarray) -> np.ndarray:
    return xyz_d50_to_lab(np.asarray(pp, dtype=np.float64) @ PROPHOTO_TO_XYZ_SDK.T)


def normalize_forward_matrix(fm: np.ndarray | None) -> np.ndarray | None:
    if fm is None:
        return None
    row_sums = fm @ np.ones(3, dtype=np.float64)
    return np.diag(D50_XYZ / row_sums) @ fm


def normalize_color_matrix(cm: np.ndarray) -> np.ndarray:
    mx = float(np.max(cm @ D50_XYZ))
    if mx > 0.0 and (mx < 0.99 or mx > 1.01):
        return cm / mx
    return cm.copy()


def fm_from_cm(cm: np.ndarray, temp_k: float) -> np.ndarray:
    """Derive colorimetric ForwardMatrix mapping WB-neutralized camera RGB -> XYZ D50."""
    xyz_ill = xy_to_xyz(temp_tint_to_xy_dng(temp_k, 0.0))
    cm_n = normalize_color_matrix(cm)
    w_cam = cm_n @ xyz_ill
    fm = cat_bradford(xyz_ill, D50_XYZ) @ np.linalg.inv(cm_n) @ np.diag(w_cam)
    return normalize_forward_matrix(fm)


def rgb_to_hsv_dng(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    v = np.max(rgb, axis=-1)
    gap = v - np.min(rgb, axis=-1)
    ok = gap > 0.0
    sg = np.where(ok, gap, 1.0)
    sv = np.where(v > 0.0, v, 1.0)
    h = np.where(
        r == v,
        (g - b) / sg,
        np.where(g == v, 2.0 + (b - r) / sg, 4.0 + (r - g) / sg),
    )
    h = np.where(h < 0.0, h + 6.0, h)
    h = np.where(ok, h, 0.0)
    s = np.where(ok, gap / sv, 0.0)
    return h, s, v


def hsv_to_rgb_dng(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    hm = np.mod(h, 6.0)
    i = np.floor(hm).astype(np.int64)
    f = hm - i
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))
    r = np.choose(i, [v, q, p, p, t, v], mode="clip")
    g = np.choose(i, [t, v, v, q, p, p], mode="clip")
    b = np.choose(i, [p, p, t, v, v, q], mode="clip")
    gray = s <= 0.0
    return np.stack(
        [np.where(gray, v, r), np.where(gray, v, g), np.where(gray, v, b)],
        axis=-1,
    )


def lookup_hsv_table(
    h: np.ndarray,
    s: np.ndarray,
    v: np.ndarray,
    table: np.ndarray,
    encoding: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    vd, hd, sd, _ = table.shape
    h_scale = 0.0 if hd < 2 else hd / 6.0
    hs = np.mod(h, 6.0) * h_scale
    ss = np.clip(s, 0.0, 1.0) * (sd - 1)
    h0 = np.floor(hs).astype(np.int64)
    s0 = np.minimum(np.floor(ss).astype(np.int64), max(0, sd - 2))
    h1 = h0 + 1
    wrap = h0 >= hd - 1
    h0 = np.where(wrap, hd - 1, h0)
    h1 = np.where(wrap, 0, h1)
    hf1 = hs - h0
    sf1 = ss - s0
    hf0, sf0 = 1.0 - hf1, 1.0 - sf1

    if vd < 2:
        e00 = table[0, h0, s0]
        e01 = table[0, h1, s0]
        e10 = table[0, h0, s0 + 1]
        e11 = table[0, h1, s0 + 1]
        a = hf0[..., None] * e00 + hf1[..., None] * e01
        b = hf0[..., None] * e10 + hf1[..., None] * e11
        return sf0[..., None] * a + sf1[..., None] * b, v

    v_enc = srgb_encode(np.clip(v, 0.0, 1.0)) if encoding == 1 else v
    vs = np.clip(v_enc, 0.0, 1.0) * (vd - 1)
    v0 = np.minimum(np.floor(vs).astype(np.int64), vd - 2)
    vf1 = vs - v0
    vf0 = 1.0 - vf1

    def _plane(vi: np.ndarray) -> np.ndarray:
        e00 = table[vi, h0, s0]
        e01 = table[vi, h1, s0]
        e10 = table[vi, h0, s0 + 1]
        e11 = table[vi, h1, s0 + 1]
        a = hf0[..., None] * e00 + hf1[..., None] * e01
        b = hf0[..., None] * e10 + hf1[..., None] * e11
        return sf0[..., None] * a + sf1[..., None] * b

    return vf0[..., None] * _plane(v0) + vf1[..., None] * _plane(v0 + 1), v_enc


def apply_hsv_table(rgb: np.ndarray, table: np.ndarray, encoding: int = 0) -> np.ndarray:
    if table.shape[0] < 2 and encoding == 1:
        x = srgb_encode(np.maximum(rgb, 0.0))
        h, s, v = rgb_to_hsv_dng(x)
        deltas, _ = lookup_hsv_table(h, s, v, table, encoding=0)
        h_out = h + deltas[..., 0] * (6.0 / 360.0)
        s_out = np.clip(s * deltas[..., 1], 0.0, 1.0)
        v_out = np.maximum(v * deltas[..., 2], 0.0)
        return srgb_decode(hsv_to_rgb_dng(h_out, s_out, v_out))
    h, s, v = rgb_to_hsv_dng(rgb)
    deltas, v_enc = lookup_hsv_table(h, s, v, table, encoding=encoding)
    h_out = h + deltas[..., 0] * (6.0 / 360.0)
    s_out = np.clip(s * deltas[..., 1], 0.0, 1.0)
    if table.shape[0] < 2:
        v_out_enc = np.maximum(v_enc * deltas[..., 2], 0.0)
        v_out = srgb_decode(v_out_enc) if encoding == 1 else v_out_enc
    else:
        v_out_enc = np.clip(v_enc * deltas[..., 2], 0.0, 1.0)
        v_out = srgb_decode(v_out_enc) if encoding == 1 else v_out_enc
    return hsv_to_rgb_dng(h_out, s_out, v_out)


class SplineAdobe:
    """Exact port of Adobe DNG SDK dng_spline_solver."""

    def __init__(self, points: np.ndarray):
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        self.X = pts[:, 0].copy()
        self.Y = pts[:, 1].copy()
        X, Y = self.X, self.Y
        n = len(X)
        if n < 2:
            raise ValueError("Tone curve must contain at least 2 points")
        S = np.zeros(n, dtype=np.float64)
        A = X[1] - X[0]
        B = (Y[1] - Y[0]) / A
        S[0] = B
        for j in range(2, n):
            C = X[j] - X[j - 1]
            D = (Y[j] - Y[j - 1]) / C
            S[j - 1] = (B * C + D * A) / (A + C)
            A, B = C, D
        S[n - 1] = 2.0 * B - S[n - 2]
        S[0] = 2.0 * S[0] - S[1]
        if n > 2:
            E = np.zeros(n, dtype=np.float64)
            F = np.zeros(n, dtype=np.float64)
            G = np.zeros(n, dtype=np.float64)
            F[0] = 0.5
            E[n - 1] = 0.5
            G[0] = 0.75 * (S[0] + S[1])
            G[n - 1] = 0.75 * (S[n - 2] + S[n - 1])
            for j in range(1, n - 1):
                A = (X[j + 1] - X[j - 1]) * 2.0
                E[j] = (X[j + 1] - X[j]) / A
                F[j] = (X[j] - X[j - 1]) / A
                G[j] = 1.5 * S[j]
            for j in range(1, n):
                A = 1.0 - F[j - 1] * E[j]
                if j != n - 1:
                    F[j] /= A
                G[j] = (G[j] - G[j - 1] * E[j]) / A
            for j in range(n - 2, -1, -1):
                G[j] = G[j] - F[j] * G[j + 1]
            S = G
        self.S = S

    def __call__(self, x: np.ndarray | float) -> np.ndarray:
        x_arr = np.asarray(x, dtype=np.float64)
        X, Y, S = self.X, self.Y, self.S
        j = np.clip(np.searchsorted(X, x_arr, side="left"), 1, len(X) - 1)
        x0, x1 = X[j - 1], X[j]
        y0, y1 = Y[j - 1], Y[j]
        s0, s1 = S[j - 1], S[j]
        A = x1 - x0
        B = (x_arr - x0) / A
        C = (x1 - x_arr) / A
        d = (
            (y0 * (2.0 - C + B) + s0 * A * B) * C * C
            + (y1 * (2.0 - B + C) - s1 * A * C) * B * B
        )
        return np.where(x_arr <= X[0], Y[0], np.where(x_arr >= X[-1], Y[-1], d))

    def table_4097(self) -> np.ndarray:
        grid = np.arange(4097, dtype=np.float64) / 4096.0
        return np.clip(self(grid), 0.0, 1.0)


def read_dcp_tags(path: Path | str) -> dict[int, Any]:
    b = Path(path).read_bytes()
    if len(b) < 8 or b[:2] not in (b"II", b"MM"):
        raise ValueError(f"Invalid DCP/TIFF header in {path}")
    bo = "<" if b[:2] == b"II" else ">"
    off = struct.unpack(bo + "I", b[4:8])[0]
    n = struct.unpack(bo + "H", b[off : off + 2])[0]
    tags: dict[int, Any] = {}
    for i in range(n):
        tag, ty, c, v = struct.unpack(bo + "HHII", b[off + 2 + i * 12 : off + 14 + i * 12])
        s = _TYPE_SIZE[ty] * c
        d = b[off + 10 + i * 12 : off + 14 + i * 12] if s <= 4 else b[v : v + s]
        if ty == 2:
            tags[tag] = d.rstrip(b"\x00").decode("utf-8", errors="replace")
        elif ty in (5, 10):
            nums = struct.unpack(f"{bo}{2 * c}{'I' if ty == 5 else 'i'}", d)
            tags[tag] = np.array(
                [nums[2 * k] / nums[2 * k + 1] for k in range(c)], dtype=np.float64
            )
        else:
            tags[tag] = np.asarray(struct.unpack(f"{bo}{c}{_TYPE_FMT[ty]}", d[:s]))
    return tags


@dataclass
class ParsedDcp:
    model: str
    profile_name: str
    cm1: np.ndarray
    cm2: np.ndarray
    fm1: np.ndarray | None
    fm2: np.ndarray | None
    ill1: int
    ill2: int
    t1_sdk: float
    t2_sdk: float
    t1_cie: float
    t2_cie: float
    hsm1: np.ndarray | None  # (V, H, S, 3)
    hsm2: np.ndarray | None
    hsm_encoding: int
    look: np.ndarray | None  # (V, H, S, 3)
    look_encoding: int
    tone_curve: np.ndarray | None  # (N, 2)
    baseline_exposure_offset: float
    default_black_render: int


def parse_dcp(path: Path | str) -> ParsedDcp:
    d = read_dcp_tags(path)
    if TAG_COLOR_MATRIX_1 not in d:
        raise ValueError(f"{path}: missing ColorMatrix1")

    def _mat(tag: int) -> np.ndarray:
        return np.asarray(d[tag], dtype=np.float64).reshape(3, 3)

    cm1 = _mat(TAG_COLOR_MATRIX_1)
    cm2 = _mat(TAG_COLOR_MATRIX_2) if TAG_COLOR_MATRIX_2 in d else cm1.copy()
    fm1 = _mat(TAG_FORWARD_MATRIX_1) if TAG_FORWARD_MATRIX_1 in d else None
    fm2 = (
        _mat(TAG_FORWARD_MATRIX_2)
        if TAG_FORWARD_MATRIX_2 in d
        else (fm1.copy() if fm1 is not None else None)
    )
    ill1 = int(d[TAG_CALIBRATION_ILLUMINANT_1][0]) if TAG_CALIBRATION_ILLUMINANT_1 in d else 17
    ill2 = int(d[TAG_CALIBRATION_ILLUMINANT_2][0]) if TAG_CALIBRATION_ILLUMINANT_2 in d else 21

    hsm1 = hsm2 = None
    if TAG_PROFILE_HUE_SAT_MAP_DIMS in d and TAG_PROFILE_HUE_SAT_MAP_DATA_1 in d:
        hd, sd, vd = [int(x) for x in d[TAG_PROFILE_HUE_SAT_MAP_DIMS]]
        hsm1 = np.asarray(d[TAG_PROFILE_HUE_SAT_MAP_DATA_1], dtype=np.float64).reshape(vd, hd, sd, 3)
        hsm2 = (
            np.asarray(d[TAG_PROFILE_HUE_SAT_MAP_DATA_2], dtype=np.float64).reshape(vd, hd, sd, 3)
            if TAG_PROFILE_HUE_SAT_MAP_DATA_2 in d
            else hsm1.copy()
        )

    look = None
    if TAG_PROFILE_LOOK_TABLE_DIMS in d and TAG_PROFILE_LOOK_TABLE_DATA in d:
        hd, sd, vd = [int(x) for x in d[TAG_PROFILE_LOOK_TABLE_DIMS]]
        look = np.asarray(d[TAG_PROFILE_LOOK_TABLE_DATA], dtype=np.float64).reshape(vd, hd, sd, 3)

    tc = None
    if TAG_PROFILE_TONE_CURVE in d:
        tc = np.asarray(d[TAG_PROFILE_TONE_CURVE], dtype=np.float64).reshape(-1, 2)

    return ParsedDcp(
        model=str(d.get(TAG_UNIQUE_CAMERA_MODEL, Path(path).stem)),
        profile_name=str(d.get(TAG_PROFILE_NAME, Path(path).stem)),
        cm1=cm1,
        cm2=cm2,
        fm1=fm1,
        fm2=fm2,
        ill1=ill1,
        ill2=ill2,
        t1_sdk=ILLUM_TEMP_SDK.get(ill1, 2850.0),
        t2_sdk=ILLUM_TEMP_SDK.get(ill2, 6500.0),
        t1_cie=ILLUM_TEMP_CIE.get(ill1, 2856.0),
        t2_cie=ILLUM_TEMP_CIE.get(ill2, 6504.0),
        hsm1=hsm1,
        hsm2=hsm2,
        hsm_encoding=int(d.get(TAG_PROFILE_HUE_SAT_MAP_ENCODING, [0])[0]),
        look=look,
        look_encoding=int(d.get(TAG_PROFILE_LOOK_TABLE_ENCODING, [0])[0]),
        tone_curve=tc,
        baseline_exposure_offset=float(d.get(TAG_BASELINE_EXPOSURE_OFFSET, [0.0])[0]),
        default_black_render=int(d.get(TAG_DEFAULT_BLACK_RENDER, [0])[0]),
    )


def _float_to_srational(val: float, denom: int = 10000) -> tuple[int, int]:
    if abs(val) < 1e-12:
        return 0, 1
    return int(round(float(val) * denom)), denom


def write_dcp(path: Path | str, tags_spec: list[tuple[int, int, Any]]) -> Path:
    """Serialize a clean-room little-endian DNG Camera Profile (.dcp, magic 0x4352).

    Strictly rejects tags 50932 (ProfileCalibrationSignature) and 51109 (BaselineExposureOffset).
    """
    seen_tags: set[int] = set()
    for tag_id, _, _ in tags_spec:
        if tag_id == TAG_PROFILE_CALIBRATION_SIGNATURE:
            raise ValueError("Refusing to write tag 50932 (ProfileCalibrationSignature)")
        if tag_id == TAG_BASELINE_EXPOSURE_OFFSET:
            raise ValueError("Refusing to write tag 51109 (BaselineExposureOffset)")
        if tag_id in seen_tags:
            raise ValueError(f"Duplicate tag id {tag_id}")
        seen_tags.add(tag_id)

    sorted_tags = sorted(tags_spec, key=lambda x: x[0])
    encoded_entries: list[tuple[int, int, int, bytes]] = []

    for tag_id, ty, val in sorted_tags:
        if ty == 2:
            raw = (str(val).encode("ascii") if isinstance(val, str) else bytes(val)) + b"\x00"
            count = len(raw)
        elif ty == 3:
            arr = np.atleast_1d(np.asarray(val, dtype=np.uint16)).ravel()
            count = int(arr.size)
            raw = arr.astype("<u2").tobytes()
        elif ty == 4:
            arr = np.atleast_1d(np.asarray(val, dtype=np.uint32)).ravel()
            count = int(arr.size)
            raw = arr.astype("<u4").tobytes()
        elif ty == 10:
            arr = np.atleast_1d(np.asarray(val, dtype=np.float64)).ravel()
            count = int(arr.size)
            pairs: list[int] = []
            for x in arr:
                num, den = _float_to_srational(float(x), denom=10000)
                pairs.extend((num, den))
            raw = struct.pack(f"<{2 * count}i", *pairs)
        elif ty == 11:
            arr = np.atleast_1d(np.asarray(val, dtype=np.float32)).ravel()
            count = int(arr.size)
            raw = arr.astype("<f4").tobytes()
        else:
            raise ValueError(f"Unsupported TIFF type {ty} for tag {tag_id}")
        encoded_entries.append((tag_id, ty, count, raw))

    n_tags = len(encoded_entries)
    ifd_offset = 8
    ifd_size = 2 + n_tags * 12 + 4
    base_data_offset = ifd_offset + ifd_size
    if base_data_offset % 4 != 0:
        lead_pad = 4 - (base_data_offset % 4)
        base_data_offset += lead_pad
    else:
        lead_pad = 0

    ifd_records = bytearray()
    payload = bytearray(b"\x00" * lead_pad)

    for tag_id, ty, count, raw in encoded_entries:
        if len(raw) <= 4:
            padded = raw + b"\x00" * (4 - len(raw))
            ifd_records += struct.pack("<HHII", tag_id, ty, count, 0)[:-4] + padded
        else:
            align = (4 - (len(payload) % 4)) % 4
            if align:
                payload += b"\x00" * align
            offset = (ifd_offset + ifd_size) + len(payload)
            ifd_records += struct.pack("<HHII", tag_id, ty, count, offset)
            payload += raw

    out_bytes = (
        b"II"
        + struct.pack("<HI", 0x4352, ifd_offset)
        + struct.pack("<H", n_tags)
        + bytes(ifd_records)
        + struct.pack("<I", 0)
        + bytes(payload)
    )
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out_bytes)
    return out_path


def decode_xmp_look_table(xmp_path: Path | str) -> tuple[np.ndarray, int, str]:
    """Decode crs:Table_<MD5> Base85+zlib LookTable from an Adobe Raw .xmp profile.

    Returns (table_vhs3, encoding_flag, table_md5).
    """
    txt = Path(xmp_path).read_text(encoding="utf-8")
    m = re.search(r'crs:Table_([0-9A-F]+)="([^"]+)"', txt)
    if not m:
        raise ValueError(f"No crs:Table_* found in {xmp_path}")
    table_id, enc = m.group(1), m.group(2)
    lut = {c: i for i, c in enumerate(ACR_XMP_BASE85_ALPHABET)}
    raw = bytearray()
    n = len(enc)
    full = (n // 5) * 5
    for i in range(0, full, 5):
        v = (
            lut[enc[i]]
            + lut[enc[i + 1]] * 85
            + lut[enc[i + 2]] * (85**2)
            + lut[enc[i + 3]] * (85**3)
            + lut[enc[i + 4]] * (85**4)
        )
        raw.extend(struct.pack("<I", v))
    rem = n - full
    if rem:
        v = sum(lut[enc[full + k]] * (85**k) for k in range(rem))
        raw.extend(struct.pack("<I", v)[: rem - 1])
    uncomp_len = struct.unpack("<I", raw[:4])[0]
    data = zlib.decompress(bytes(raw[4:]))
    if len(data) != uncomp_len:
        raise ValueError(f"Decompressed length mismatch: expected {uncomp_len}, got {len(data)}")
    hdr = struct.unpack("<5I", data[:20])
    # hdr = (0, 1, hueDivs, satDivs, valDivs)
    h_divs, s_divs, v_divs = hdr[2], hdr[3], hdr[4]
    expected_bytes = 20 + h_divs * s_divs * v_divs * 3 * 4 + 4
    if len(data) != expected_bytes:
        raise ValueError(f"LookTable payload mismatch: hdr={hdr}, len={len(data)}, expected={expected_bytes}")
    enc_flag = int(struct.unpack("<I", data[-4:])[0])
    tbl = np.frombuffer(data[20:-4], dtype="<f4").reshape(v_divs, h_divs, s_divs, 3).astype(np.float64)
    return tbl, enc_flag, table_id
