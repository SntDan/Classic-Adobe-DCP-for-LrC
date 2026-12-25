#!/usr/bin/env python3
"""Build, self-test, and optionally install classic Adobe Standard/Color profiles for any camera."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np

from classic_adobe_dcp.compiler import (
    DEFAULT_GROUP,
    DEFAULT_PREFIX,
    DEFAULT_REF_CAMERA,
    PV2012_ADOBE_COLOR,
    build_classic_profiles,
    list_available_cameras,
)
from classic_adobe_dcp.dcp_tools import (
    TAG_BASELINE_EXPOSURE_OFFSET,
    TAG_DEFAULT_BLACK_RENDER,
    TAG_PROFILE_CALIBRATION_SIGNATURE,
    XYZ_TO_PROPHOTO_SDK,
    SplineAdobe,
    normalize_forward_matrix,
    parse_dcp,
    read_dcp_tags,
)

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_DIST = PROJECT_ROOT / "dist"


def _default_camera_raw_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Adobe" / "CameraRaw"
    return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Adobe" / "CameraRaw"


DEFAULT_INSTALL_DIR = _default_camera_raw_dir() / "CameraProfiles" / "Classic_Adobe"
DEFAULT_SETTINGS_INSTALL_DIR = _default_camera_raw_dir() / "Settings" / "Classic_Adobe"

CRS_NS = "{http://ns.adobe.com/camera-raw-settings/1.0/}"
RDF_NS = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"


def audit_dcp_binary(
    path: Path,
    *,
    target_model: str,
    expected_name: str,
    expected_ill1: int,
    expected_ill2: int,
    expect_tc: bool = False,
) -> None:
    raw = path.read_bytes()
    for forbidden in (b"com.adobe", b"Adobe Systems", b"adobe systems"):
        if forbidden in raw or forbidden.lower() in raw.lower():
            raise AssertionError(f"{path.name}: found forbidden string {forbidden!r}")
    tags = read_dcp_tags(path)
    if TAG_PROFILE_CALIBRATION_SIGNATURE in tags:
        raise AssertionError(f"{path.name}: forbidden tag 50932 present")
    if TAG_BASELINE_EXPOSURE_OFFSET in tags:
        raise AssertionError(f"{path.name}: forbidden tag 51109 present")
    dbr = int(tags.get(TAG_DEFAULT_BLACK_RENDER, [-1])[0])
    if dbr != 0:
        raise AssertionError(f"{path.name}: DefaultBlackRender={dbr}, expected 0")

    parsed = parse_dcp(path)
    assert parsed.model == target_model, f"Unexpected model: {parsed.model!r}"
    assert parsed.profile_name == expected_name, f"Unexpected name: {parsed.profile_name!r}"
    assert parsed.ill1 == expected_ill1 and parsed.ill2 == expected_ill2
    assert parsed.hsm1 is not None and parsed.hsm2 is not None
    assert parsed.look is not None
    if expect_tc:
        assert parsed.tone_curve is not None, f"{path.name}: expected ProfileToneCurve"
        tab = SplineAdobe(parsed.tone_curve).table_4097()
        assert np.all(np.diff(tab) > 0.0), f"{path.name}: tone curve not strictly monotonic"
    else:
        assert parsed.tone_curve is None, f"{path.name}: expected ProfileToneCurve to be omitted"

    pp1 = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(parsed.fm1)
    pp2 = XYZ_TO_PROPHOTO_SDK @ normalize_forward_matrix(parsed.fm2)
    print(
        f"  [PASS] {path.name} ({len(raw):,} B) | Name={parsed.profile_name!r} | "
        f"HSM={parsed.hsm1.shape}(enc={parsed.hsm_encoding}) | "
        f"Look={parsed.look.shape}(enc={parsed.look_encoding}) | "
        f"DBR={dbr} | PP_FM2=[{pp2.min():.4f}, {pp2.max():.4f}] | PP_FM1=[{pp1.min():.4f}, {pp1.max():.4f}]"
    )


def audit_xmp_profile(
    path: Path,
    *,
    target_model: str,
    expected_uuid: str,
    expected_base: str,
    expected_md5: str,
) -> None:
    raw = path.read_text(encoding="utf-8")
    for forbidden in ("Adobe Systems", "com.adobe"):
        if forbidden.lower() in raw.lower():
            raise AssertionError(f"{path.name}: found forbidden string {forbidden!r}")
    root = ET.fromstring(raw)
    desc = root.find(f".//{RDF_NS}Description")
    assert desc is not None, f"{path.name}: missing rdf:Description"
    attrs = desc.attrib
    assert attrs.get(f"{CRS_NS}CameraModelRestriction") == target_model
    assert attrs.get(f"{CRS_NS}CameraProfile") == expected_base
    assert attrs.get(f"{CRS_NS}UUID") == expected_uuid
    assert attrs.get(f"{CRS_NS}SupportsAmount") == "False"
    assert attrs.get(f"{CRS_NS}LookTable") == expected_md5
    tbl = attrs.get(f"{CRS_NS}Table_{expected_md5}", "")
    assert len(tbl) > 100_000, f"{path.name}: Table_{expected_md5} unexpectedly short ({len(tbl)})"

    tc_items = [li.text.strip() for li in desc.findall(f"{CRS_NS}ToneCurvePV2012/{RDF_NS}Seq/{RDF_NS}li")]
    expected_tc = [f"{int(round(x * 255))}, {int(round(y * 255))}" for x, y in PV2012_ADOBE_COLOR]
    assert tc_items == expected_tc, f"{path.name}: ToneCurvePV2012 mismatch: {tc_items}"
    print(
        f"  [PASS] {path.name} ({path.stat().st_size:,} B) | UUID={expected_uuid} | "
        f"Base={expected_base!r} | LookTable={expected_md5} ({len(tbl):,} B) | "
        f"Model={target_model!r} | PV2012={len(tc_items)} pts"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build classic pre-2018 Adobe Standard/Color profiles (.dcp + .xmp) for any camera."
    )
    parser.add_argument("--list-cameras", action="store_true", help="List locally installed Adobe Standard models.")
    parser.add_argument("--search", type=str, default=None, help="Case-insensitive filter for --list-cameras.")
    parser.add_argument("--camera", type=str, default=None, help='Target camera model (e.g. "Canon EOS R6 Mark II").')
    parser.add_argument(
        "--ref-camera",
        type=str,
        default=DEFAULT_REF_CAMERA,
        help=f'Legacy negative-FM reference camera (default: "{DEFAULT_REF_CAMERA}").',
    )
    parser.add_argument(
        "--mode",
        choices=("auto", "bridge", "cm2fm"),
        default="auto",
        help="Mapping mode: auto (bridge when compatible, else cm2fm), bridge, or cm2fm.",
    )
    parser.add_argument("--prefix", type=str, default=DEFAULT_PREFIX, help='Profile name prefix (default: "Classic Adobe").')
    parser.add_argument("--group", type=str, default=DEFAULT_GROUP, help='LrC profile group (default: "Classic Adobe").')
    parser.add_argument(
        "--adobe-dir",
        type=Path,
        default=None,
        help="Optional root folder containing CameraProfiles/ and Settings/ from Adobe Camera Raw.",
    )
    parser.add_argument("--dist-dir", type=Path, default=DEFAULT_DIST)
    parser.add_argument("--with-ablation", action="store_true", help="Also build cm2fm ablation DCP when using bridge mode.")
    parser.add_argument("--install", action="store_true", help="Install base .dcp and outer .xmp into CameraRaw dir.")
    parser.add_argument("--install-dir", type=Path, default=DEFAULT_INSTALL_DIR)
    parser.add_argument("--settings-install-dir", type=Path, default=DEFAULT_SETTINGS_INSTALL_DIR)
    args = parser.parse_args()

    if args.list_cameras:
        cams = list_available_cameras(adobe_dir=args.adobe_dir, search=args.search)
        for model, _, is_legacy in cams:
            tag = "legacy-FM" if is_legacy else "new-FM   "
            print(f"  [{tag}] {model}")
        print(f"Total: {len(cams)} camera(s)")
        return 0

    if not args.camera:
        parser.error("Provide --camera <model> (or use --list-cameras to inspect installed models).")

    res = build_classic_profiles(
        args.camera,
        args.dist_dir,
        ref_camera=args.ref_camera,
        mode=args.mode,
        prefix=args.prefix,
        group=args.group,
        adobe_dir=args.adobe_dir,
        with_ablation=args.with_ablation,
    )

    print(f"=== CLASSIC ADOBE PROFILE BUILD ===")
    print(f"  Target: {res.target_model}")
    print(f"  Ref   : {res.ref_model} (PP_FM2=[{res.ref_pp_fm2.min():.4f}, {res.ref_pp_fm2.max():.4f}])")
    print(f"  Mode  : {res.used_mode} (requested: {res.requested_mode})", end="")
    if res.shared_styles:
        print(f" | shared styles: {res.shared_styles}")
    elif res.fallback_reason:
        print(f" | fallback reason: {res.fallback_reason}")
    else:
        print()
    print(
        f"  PP_FM2: before=[{res.target_pp_fm2_before.min():.4f}, {res.target_pp_fm2_before.max():.4f}] "
        f"-> after=[{res.result_pp_fm2_after.min():.4f}, {res.result_pp_fm2_after.max():.4f}]"
    )
    if res.m_sensor is not None:
        print(f"  M_sensor (mean):\n{np.round(res.m_sensor, 4)}")

    print("\n=== DCP & XMP BINARY/XML SELF-TESTS ===")
    audit_dcp_binary(
        res.written_files["std"],
        target_model=res.target_model,
        expected_name=res.base_name,
        expected_ill1=res.ill1,
        expected_ill2=res.ill2,
    )
    audit_xmp_profile(
        res.written_files["color_xmp"],
        target_model=res.target_model,
        expected_uuid=res.xmp_uuid,
        expected_base=res.base_name,
        expected_md5=res.xmp_look_md5,
    )
    if "ablation" in res.written_files:
        audit_dcp_binary(
            res.written_files["ablation"],
            target_model=res.target_model,
            expected_name=f"{args.prefix} CM2FM Baseline (Ablation)",
            expected_ill1=res.ill1,
            expected_ill2=res.ill2,
        )

    if args.install:
        args.install_dir.mkdir(parents=True, exist_ok=True)
        args.settings_install_dir.mkdir(parents=True, exist_ok=True)

        dst_dcp = args.install_dir / res.written_files["std"].name
        shutil.copy2(res.written_files["std"], dst_dcp)
        print(f"  [INSTALLED DCP] {dst_dcp}")

        dst_xmp = args.settings_install_dir / res.written_files["color_xmp"].name
        shutil.copy2(res.written_files["color_xmp"], dst_xmp)
        print(f"  [INSTALLED XMP] {dst_xmp}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
