"""Universal compiler restoring pre-2018 classic Adobe Standard / Adobe Color pipelines."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any
import uuid

import numpy as np

from .dcp_tools import (
    TAG_CALIBRATION_ILLUMINANT_1,
    TAG_CALIBRATION_ILLUMINANT_2,
    TAG_COLOR_MATRIX_1,
    TAG_COLOR_MATRIX_2,
    TAG_DEFAULT_BLACK_RENDER,
    TAG_FORWARD_MATRIX_1,
    TAG_FORWARD_MATRIX_2,
    TAG_PROFILE_COPYRIGHT,
    TAG_PROFILE_EMBED_POLICY,
    TAG_PROFILE_HUE_SAT_MAP_DATA_1,
    TAG_PROFILE_HUE_SAT_MAP_DATA_2,
    TAG_PROFILE_HUE_SAT_MAP_DIMS,
    TAG_PROFILE_HUE_SAT_MAP_ENCODING,
    TAG_PROFILE_LOOK_TABLE_DATA,
    TAG_PROFILE_LOOK_TABLE_DIMS,
    TAG_PROFILE_LOOK_TABLE_ENCODING,
    TAG_PROFILE_NAME,
    TAG_UNIQUE_CAMERA_MODEL,
    XYZ_TO_PROPHOTO_SDK,
    ParsedDcp,
    apply_hsv_table,
    decode_xmp_look_table,
    fm_from_cm,
    hsv_to_rgb_dng,
    normalize_forward_matrix,
    parse_dcp,
    srgb_decode,
    write_dcp,
)

DEFAULT_ADOBE_ROOTS: tuple[Path, ...] = (
    # Windows
    Path(r"C:\Program Files\Adobe\Adobe Lightroom Classic\Resources"),
    Path(r"C:\ProgramData\Adobe\CameraRaw"),
    # macOS
    Path("/Applications/Adobe Lightroom Classic/Adobe Lightroom Classic.app/Contents/Resources"),
    Path("/Library/Application Support/Adobe/CameraRaw"),
)

ADOBE_COLOR_REL_PATHS: tuple[str, ...] = (
    "Settings/Adobe/Profiles/Adobe Raw/Adobe Color.xmp",
    "Settings/Adobe/Adobe Raw/Adobe Color.xmp",
)

DEFAULT_REF_CAMERA = "Canon EOS 5D Mark III"
DEFAULT_PREFIX = "Classic Adobe"
DEFAULT_GROUP = "Classic Adobe"
BRIDGE_STYLES: tuple[str, ...] = ("Camera Neutral", "Camera Faithful")

PV2012_ADOBE_COLOR = (
    np.array(
        [
            [0.0, 0.0],
            [22.0, 16.0],
            [40.0, 35.0],
            [127.0, 127.0],
            [224.0, 230.0],
            [240.0, 246.0],
            [255.0, 255.0],
        ],
        dtype=np.float64,
    )
    / 255.0
)

PROFILE_COPYRIGHT_CLEAN = (
    "Unofficial clean-room camera profile (CC BY-NC-SA 4.0); "
    "built locally from installed camera profiles, not affiliated with Canon or Adobe."
)


@dataclass
class BuildResult:
    target_model: str
    ref_model: str
    requested_mode: str
    used_mode: str
    fallback_reason: str | None
    shared_styles: list[str]
    m_sensor: np.ndarray | None
    m_by_style: dict[str, np.ndarray]
    fm1: np.ndarray
    fm2: np.ndarray
    target_pp_fm2_before: np.ndarray
    result_pp_fm2_after: np.ndarray
    ref_pp_fm2: np.ndarray
    ill1: int
    ill2: int
    base_name: str
    color_name: str
    group: str
    xmp_uuid: str
    xmp_look_md5: str
    written_files: dict[str, Path]


def safe_filename(text: str) -> str:
    return "".join(c if c.isalnum() or c in (" ", "-", "_", ".", "(", ")") else "_" for c in text).strip()


def discover_adobe_roots(adobe_dir: Path | None = None) -> list[Path]:
    roots: list[Path] = []
    if adobe_dir is not None:
        p = Path(adobe_dir)
        if not p.is_dir():
            raise FileNotFoundError(f"Provided --adobe-dir does not exist: {p}")
        roots.append(p)
    for r in DEFAULT_ADOBE_ROOTS:
        if r.is_dir() and r not in roots:
            roots.append(r)
    if not roots:
        raise FileNotFoundError(
            "No Adobe Camera Raw / Lightroom Classic Resources directory found. "
            "Install Lightroom Classic, Camera Raw, or Adobe DNG Converter, or pass --adobe-dir <path>."
        )
    return roots


def list_available_cameras(
    adobe_dir: Path | None = None,
    search: str | None = None,
) -> list[tuple[str, Path, bool]]:
    """Return sorted (camera_model, dcp_path, is_legacy_neg_fm) entries from installed Adobe Standard DCPs."""
    roots = discover_adobe_roots(adobe_dir)
    seen: dict[str, tuple[str, Path, bool]] = {}
    needle = search.lower() if search else None

    for root in roots:
        std_dir = root / "CameraProfiles" / "Adobe Standard"
        if not std_dir.is_dir():
            continue
        for fp in sorted(std_dir.glob("* Adobe Standard.dcp")):
            model = fp.name[: -len(" Adobe Standard.dcp")]
            key = model.lower()
            if key in seen:
                continue
            if needle and needle not in key:
                continue
            is_legacy = False
            try:
                p = parse_dcp(fp)
                if p.fm2 is not None:
                    pp2 = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(p.fm2)
                    is_legacy = bool(pp2.min() < -0.05)
            except Exception:
                continue
            seen[key] = (model, fp, is_legacy)

    return sorted(seen.values(), key=lambda x: x[0].lower())


def find_adobe_standard_dcp(camera: str, adobe_dir: Path | None = None) -> Path:
    """Resolve an Adobe Standard DCP by exact camera model name or unambiguous substring."""
    all_cams = list_available_cameras(adobe_dir=adobe_dir)
    query = camera.strip().lower()
    for model, fp, _ in all_cams:
        if model.lower() == query:
            return fp
    matches = [(model, fp) for model, fp, _ in all_cams if query in model.lower()]
    if len(matches) == 1:
        return matches[0][1]
    if not matches:
        raise FileNotFoundError(
            f"No Adobe Standard DCP found matching {camera!r}. "
            "Run `python build_classic_dcp.py --list-cameras --search <keyword>` to inspect installed models."
        )
    preview = ", ".join(m for m, _ in matches[:12])
    suffix = f" (and {len(matches) - 12} more)" if len(matches) > 12 else ""
    raise ValueError(
        f"Ambiguous camera name {camera!r}; matched {len(matches)} models: {preview}{suffix}. "
        "Pass the exact camera model name."
    )


def find_adobe_color_xmp(adobe_dir: Path | None = None) -> Path:
    roots = discover_adobe_roots(adobe_dir)
    for root in roots:
        for rel in ADOBE_COLOR_REL_PATHS:
            candidate = root / Path(rel)
            if candidate.is_file():
                return candidate
    searched = ", ".join(str(r) for r in roots)
    raise FileNotFoundError(
        f"Could not find Adobe Color.xmp under: {searched}. "
        "Install Lightroom Classic / Camera Raw or pass --adobe-dir <path>."
    )


def _find_camera_style_dcp(model: str, style: str, roots: list[Path]) -> Path | None:
    model_l = model.lower()
    style_l = style.lower()
    for root in roots:
        cam_base = root / "CameraProfiles" / "Camera"
        if not cam_base.is_dir():
            continue
        direct = cam_base / model
        cand_dirs: list[Path] = []
        if direct.is_dir():
            cand_dirs.append(direct)
        else:
            for d in cam_base.iterdir():
                if d.is_dir() and d.name.lower() == model_l:
                    cand_dirs.append(d)
        for d in cand_dirs:
            for fp in sorted(d.glob("*.dcp")):
                if fp.stem.lower().endswith(style_l):
                    return fp
    return None


def find_shared_camera_styles(
    target_model: str,
    ref_model: str,
    adobe_dir: Path | None = None,
    styles: tuple[str, ...] = BRIDGE_STYLES,
) -> list[tuple[str, Path, Path]]:
    """Return shared Camera Matching DCP pairs where both profiles have LookTable and ~Identity FM."""
    roots = discover_adobe_roots(adobe_dir)
    shared: list[tuple[str, Path, Path]] = []
    for st in styles:
        ft = _find_camera_style_dcp(target_model, st, roots)
        fr = _find_camera_style_dcp(ref_model, st, roots)
        if ft is None or fr is None:
            continue
        pt, pr = parse_dcp(ft), parse_dcp(fr)
        if pt.look is None or pr.look is None or pt.fm2 is None or pr.fm2 is None:
            continue
        ppt = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(pt.fm2)
        ppr = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(pr.fm2)
        if np.max(np.abs(ppt - np.eye(3))) > 0.02 or np.max(np.abs(ppr - np.eye(3))) > 0.02:
            continue
        shared.append((st, fr, ft))
    return shared


def _normalize_rows(mat: np.ndarray) -> np.ndarray:
    rs = mat @ np.ones(3, dtype=np.float64)
    return np.diag(1.0 / rs) @ mat


def _fit_look_jacobian_row_norm(prof: ParsedDcp, v_idx: int, s_ring: float = 1.0 / 15.0, n_hues: int = 36) -> np.ndarray:
    """Fit exact row-sum-1 linear Jacobian of ProfileLookTable around neutral [v_lin, v_lin, v_lin]."""
    if prof.look is None:
        raise ValueError(f"Profile {prof.model} / {prof.profile_name} missing ProfileLookTable")
    v_s = v_idx / 15.0
    v_l = float(srgb_decode(v_s))
    hs = np.arange(n_hues, dtype=np.float64) * (6.0 / n_hues)
    s_arr = np.full(n_hues, s_ring, dtype=np.float64)
    v_arr = np.full(n_hues, v_s, dtype=np.float64)
    cam_lin = srgb_decode(hsv_to_rgb_dng(hs, s_arr, v_arr))
    neut = np.array([[v_l, v_l, v_l]], dtype=np.float64)
    y_n = apply_hsv_table(neut, prof.look, prof.look_encoding)[0]
    y = apply_hsv_table(cam_lin, prof.look, prof.look_encoding)
    dx = (cam_lin - v_l) / v_l
    dy = (y - y_n) / y_n[1]
    J = np.eye(3, dtype=np.float64)
    for r in range(3):
        cols = [c for c in range(3) if c != r]
        Ar = np.column_stack([dx[:, c] - dx[:, r] for c in cols])
        br = dy[:, r] - dx[:, r]
        sol, _, _, _ = np.linalg.lstsq(Ar, br, rcond=None)
        for k, c in enumerate(cols):
            J[r, c] = sol[k]
        J[r, r] = 1.0 - float(np.sum(sol))
    return J


def derive_sensor_bridge_matrix(
    style_pairs: list[tuple[str, ParsedDcp, ParsedDcp]],
    v_indices: tuple[int, ...] = (4, 6, 8, 10, 12),
    s_ring: float = 1.0 / 15.0,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Derive target -> ref sensor bridge matrix from shared Camera Matching LookTables."""
    m_by_style: dict[str, np.ndarray] = {}
    for label, p_ref, p_tgt in style_pairs:
        ms = []
        for vi in v_indices:
            j_ref = _fit_look_jacobian_row_norm(p_ref, vi, s_ring=s_ring)
            j_tgt = _fit_look_jacobian_row_norm(p_tgt, vi, s_ring=s_ring)
            ms.append(_normalize_rows(np.linalg.inv(j_ref) @ j_tgt))
        m_by_style[label] = _normalize_rows(np.mean(ms, axis=0))
    m_sensor = _normalize_rows(np.mean(list(m_by_style.values()), axis=0))
    return m_sensor, m_by_style


def _is_bridge_matrix_sane(m: np.ndarray) -> tuple[bool, str]:
    diag = np.diag(m)
    off = m - np.diag(diag)
    if np.any(diag < 0.80) or np.any(diag > 1.15):
        return False, f"bridge diag out of [0.80, 1.15]: {np.round(diag, 3).tolist()}"
    max_off = float(np.max(np.abs(off)))
    if max_off > 0.25:
        return False, f"bridge max off-diagonal {max_off:.3f} > 0.25"
    return True, "ok"


def _common_tags(
    target_std: ParsedDcp,
    ref_std: ParsedDcp,
    profile_name: str,
    fm1: np.ndarray,
    fm2: np.ndarray,
) -> list[tuple[int, int, Any]]:
    if ref_std.hsm1 is None or ref_std.hsm2 is None:
        raise ValueError(f"Reference profile {ref_std.model} missing HueSatMap data")
    vd_h, hd_h, sd_h, _ = ref_std.hsm1.shape
    return [
        (TAG_UNIQUE_CAMERA_MODEL, 2, target_std.model),
        (TAG_COLOR_MATRIX_1, 10, target_std.cm1.reshape(-1)),
        (TAG_COLOR_MATRIX_2, 10, target_std.cm2.reshape(-1)),
        (TAG_CALIBRATION_ILLUMINANT_1, 3, [int(target_std.ill1)]),
        (TAG_CALIBRATION_ILLUMINANT_2, 3, [int(target_std.ill2)]),
        (TAG_PROFILE_NAME, 2, profile_name),
        (TAG_PROFILE_HUE_SAT_MAP_DIMS, 4, [hd_h, sd_h, vd_h]),
        (TAG_PROFILE_HUE_SAT_MAP_DATA_1, 11, ref_std.hsm1.astype(np.float32).reshape(-1)),
        (TAG_PROFILE_HUE_SAT_MAP_DATA_2, 11, ref_std.hsm2.astype(np.float32).reshape(-1)),
        (TAG_PROFILE_HUE_SAT_MAP_ENCODING, 4, [int(ref_std.hsm_encoding)]),
        (TAG_PROFILE_EMBED_POLICY, 4, [0]),
        (TAG_PROFILE_COPYRIGHT, 2, PROFILE_COPYRIGHT_CLEAN),
        (TAG_FORWARD_MATRIX_1, 10, fm1.reshape(-1)),
        (TAG_FORWARD_MATRIX_2, 10, fm2.reshape(-1)),
        (TAG_DEFAULT_BLACK_RENDER, 4, [0]),
    ]


def build_adobe_color_xmp(
    adobe_color_xmp_path: Path,
    out_path: Path,
    *,
    target_model: str,
    base_name: str,
    color_name: str,
    group: str,
    ref_model: str,
) -> tuple[Path, str, str]:
    """Build outer Enhanced Profile .xmp referencing base_name."""
    src_text = adobe_color_xmp_path.read_text(encoding="utf-8")
    m_md5 = re.search(r'crs:LookTable="([0-9A-Fa-f]{32})"', src_text)
    if not m_md5:
        raise ValueError(f"Could not find crs:LookTable MD5 in {adobe_color_xmp_path}")
    look_md5 = m_md5.group(1).upper()
    m_tbl = re.search(rf'crs:Table_{look_md5}="([^"]+)"', src_text)
    if not m_tbl:
        raise ValueError(f"Could not find crs:Table_{look_md5} payload in {adobe_color_xmp_path}")
    base85_payload = m_tbl.group(1)

    xmp_uuid = uuid.uuid5(
        uuid.NAMESPACE_DNS, f"classic-adobe-dcp.{target_model}.{color_name}.v1"
    ).hex.upper()

    pv_items = "\n".join(
        f"     <rdf:li>{int(round(x * 255))}, {int(round(y * 255))}</rdf:li>"
        for x, y in PV2012_ADOBE_COLOR
    )
    xmp_text = f"""<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Classic-Adobe-DCP-for-LrC">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
   crs:PresetType="Look"
   crs:Cluster=""
   crs:UUID="{xmp_uuid}"
   crs:SupportsAmount="False"
   crs:SupportsColor="True"
   crs:SupportsMonochrome="False"
   crs:SupportsHighDynamicRange="True"
   crs:SupportsNormalDynamicRange="True"
   crs:SupportsSceneReferred="True"
   crs:SupportsOutputReferred="False"
   crs:CameraModelRestriction="{target_model}"
   crs:Copyright="{PROFILE_COPYRIGHT_CLEAN}"
   crs:ContactInfo=""
   crs:Version="10.3"
   crs:ProcessVersion="10.0"
   crs:ConvertToGrayscale="False"
   crs:CameraProfile="{base_name}"
   crs:LookTable="{look_md5}"
   crs:Table_{look_md5}="{base85_payload}"
   crs:HasSettings="True">
   <crs:Name>
    <rdf:Alt>
     <rdf:li xml:lang="x-default">{color_name}</rdf:li>
    </rdf:Alt>
   </crs:Name>
   <crs:ShortName>
    <rdf:Alt>
     <rdf:li xml:lang="x-default"/>
    </rdf:Alt>
   </crs:ShortName>
   <crs:SortName>
    <rdf:Alt>
     <rdf:li xml:lang="x-default"/>
    </rdf:Alt>
   </crs:SortName>
   <crs:Group>
    <rdf:Alt>
     <rdf:li xml:lang="x-default">{group}</rdf:li>
    </rdf:Alt>
   </crs:Group>
   <crs:Description>
    <rdf:Alt>
     <rdf:li xml:lang="x-default">Two-layer Adobe Color look stacked on {base_name} (ref: {ref_model}) for {target_model}.</rdf:li>
    </rdf:Alt>
   </crs:Description>
   <crs:ToneCurvePV2012>
    <rdf:Seq>
{pv_items}
    </rdf:Seq>
   </crs:ToneCurvePV2012>
   <crs:ToneCurvePV2012Red>
    <rdf:Seq>
     <rdf:li>0, 0</rdf:li>
     <rdf:li>255, 255</rdf:li>
    </rdf:Seq>
   </crs:ToneCurvePV2012Red>
   <crs:ToneCurvePV2012Green>
    <rdf:Seq>
     <rdf:li>0, 0</rdf:li>
     <rdf:li>255, 255</rdf:li>
    </rdf:Seq>
   </crs:ToneCurvePV2012Green>
   <crs:ToneCurvePV2012Blue>
    <rdf:Seq>
     <rdf:li>0, 0</rdf:li>
     <rdf:li>255, 255</rdf:li>
    </rdf:Seq>
   </crs:ToneCurvePV2012Blue>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
"""
    out_path.write_text(xmp_text, encoding="utf-8")
    return out_path, xmp_uuid, look_md5


def build_classic_profiles(
    target_camera: str,
    dist_dir: Path | str,
    *,
    ref_camera: str = DEFAULT_REF_CAMERA,
    mode: str = "auto",
    prefix: str = DEFAULT_PREFIX,
    group: str = DEFAULT_GROUP,
    adobe_dir: Path | None = None,
    with_ablation: bool = False,
) -> BuildResult:
    """Compile classic Adobe Standard (.dcp) and Adobe Color (.xmp) for any ACR-supported camera."""
    if mode not in ("auto", "bridge", "cm2fm"):
        raise ValueError(f"Invalid mode {mode!r}; expected 'auto', 'bridge', or 'cm2fm'.")

    target_dcp_path = find_adobe_standard_dcp(target_camera, adobe_dir=adobe_dir)
    ref_dcp_path = find_adobe_standard_dcp(ref_camera, adobe_dir=adobe_dir)
    adobe_color_xmp_path = find_adobe_color_xmp(adobe_dir=adobe_dir)

    target_std = parse_dcp(target_dcp_path)
    ref_std = parse_dcp(ref_dcp_path)
    _, _, ac_md5 = decode_xmp_look_table(adobe_color_xmp_path)

    if target_std.fm2 is None:
        raise ValueError(f"Target camera {target_std.model!r} Adobe Standard DCP missing ForwardMatrix2")
    if ref_std.fm1 is None or ref_std.fm2 is None or ref_std.look is None or ref_std.hsm1 is None:
        raise ValueError(f"Reference camera {ref_std.model!r} Adobe Standard DCP missing FM/HSM/LookTable")

    ref_pp_fm2 = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(ref_std.fm2)
    if ref_pp_fm2.min() >= -0.05:
        print(
            f"[WARN] Reference camera {ref_std.model!r} does not use a legacy negative-off-diagonal "
            f"ForwardMatrix (PP_FM2 min={ref_pp_fm2.min():.4f}). Consider --ref-camera \"Canon EOS 5D Mark III\"."
        )
    if ac_md5 != "E1095149FDB39D7A057BAB208837E2E1":
        print(f"[WARN] Unexpected Adobe Color LookTable MD5: {ac_md5}")

    target_pp_fm2_before = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(target_std.fm2)

    same_brand = target_std.model.split()[0].lower() == ref_std.model.split()[0].lower()
    m_sensor: np.ndarray | None = None
    m_by_style: dict[str, np.ndarray] = {}
    shared_style_names: list[str] = []
    fallback_reason: str | None = None
    used_mode = "cm2fm"

    if mode in ("auto", "bridge"):
        if mode == "auto" and not same_brand:
            fallback_reason = (
                f"cross-brand target ({target_std.model.split()[0]}) vs ref ({ref_std.model.split()[0]})"
            )
        else:
            style_files = find_shared_camera_styles(target_std.model, ref_std.model, adobe_dir=adobe_dir)
            if not style_files:
                if mode == "bridge":
                    raise ValueError(
                        f"Mode 'bridge' requested, but no compatible shared Camera Matching styles "
                        f"({', '.join(BRIDGE_STYLES)}) with ~Identity FM were found for "
                        f"{target_std.model!r} and {ref_std.model!r}."
                    )
                fallback_reason = "no compatible shared Camera Neutral/Faithful styles"
            else:
                parsed_pairs = [(st, parse_dcp(fr), parse_dcp(ft)) for st, fr, ft in style_files]
                m_cand, m_styles = derive_sensor_bridge_matrix(parsed_pairs)
                sane, reason = _is_bridge_matrix_sane(m_cand)
                if not sane and mode == "auto":
                    fallback_reason = reason
                else:
                    if not sane:
                        print(f"[WARN] Forced bridge mode despite sanity warning: {reason}")
                    m_sensor = m_cand
                    m_by_style = m_styles
                    shared_style_names = [st for st, _, _ in style_files]
                    used_mode = "bridge"

    if used_mode == "bridge" and m_sensor is not None:
        fm1 = normalize_forward_matrix(normalize_forward_matrix(ref_std.fm1) @ m_sensor)
        fm2 = normalize_forward_matrix(normalize_forward_matrix(ref_std.fm2) @ m_sensor)
    else:
        fm1 = fm_from_cm(target_std.cm1, target_std.t1_sdk)
        fm2 = fm_from_cm(target_std.cm2, target_std.t2_sdk)

    result_pp_fm2_after = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(fm2)

    base_name = f"{prefix} Standard"
    color_name = f"{prefix} Color"
    safe_model = safe_filename(target_std.model)
    safe_prefix = safe_filename(prefix)

    out_dir = Path(dist_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    # 1. Base DCP: {prefix} Standard
    vd_l, hd_l, sd_l, _ = ref_std.look.shape
    tags_std = _common_tags(target_std, ref_std, base_name, fm1, fm2)
    tags_std.extend(
        [
            (TAG_PROFILE_LOOK_TABLE_DIMS, 4, [hd_l, sd_l, vd_l]),
            (TAG_PROFILE_LOOK_TABLE_DATA, 11, ref_std.look.astype(np.float32).reshape(-1)),
            (TAG_PROFILE_LOOK_TABLE_ENCODING, 4, [int(ref_std.look_encoding)]),
        ]
    )
    written["std"] = write_dcp(out_dir / f"{safe_model} - {safe_prefix} Standard.dcp", tags_std)

    # 2. Outer Enhanced XMP: {prefix} Color (exact two-layer Adobe pipeline)
    xmp_path, xmp_uuid, look_md5 = build_adobe_color_xmp(
        adobe_color_xmp_path,
        out_dir / f"{safe_model} - {safe_prefix} Color.xmp",
        target_model=target_std.model,
        base_name=base_name,
        color_name=color_name,
        group=group,
        ref_model=ref_std.model,
    )
    written["color_xmp"] = xmp_path

    # 3. Optional cm2fm ablation DCP when running in bridge mode
    if with_ablation and used_mode == "bridge":
        fm1_cm = fm_from_cm(target_std.cm1, target_std.t1_sdk)
        fm2_cm = fm_from_cm(target_std.cm2, target_std.t2_sdk)
        abl_name = f"{prefix} CM2FM Baseline (Ablation)"
        tags_abl = _common_tags(target_std, ref_std, abl_name, fm1_cm, fm2_cm)
        tags_abl.extend(
            [
                (TAG_PROFILE_LOOK_TABLE_DIMS, 4, [hd_l, sd_l, vd_l]),
                (TAG_PROFILE_LOOK_TABLE_DATA, 11, ref_std.look.astype(np.float32).reshape(-1)),
                (TAG_PROFILE_LOOK_TABLE_ENCODING, 4, [int(ref_std.look_encoding)]),
            ]
        )
        written["ablation"] = write_dcp(
            out_dir / f"{safe_model} - {safe_prefix} CM2FM Baseline (Ablation).dcp", tags_abl
        )

    return BuildResult(
        target_model=target_std.model,
        ref_model=ref_std.model,
        requested_mode=mode,
        used_mode=used_mode,
        fallback_reason=fallback_reason,
        shared_styles=shared_style_names,
        m_sensor=m_sensor,
        m_by_style=m_by_style,
        fm1=fm1,
        fm2=fm2,
        target_pp_fm2_before=target_pp_fm2_before,
        result_pp_fm2_after=result_pp_fm2_after,
        ref_pp_fm2=ref_pp_fm2,
        ill1=int(target_std.ill1),
        ill2=int(target_std.ill2),
        base_name=base_name,
        color_name=color_name,
        group=group,
        xmp_uuid=xmp_uuid,
        xmp_look_md5=look_md5,
        written_files=written,
    )
