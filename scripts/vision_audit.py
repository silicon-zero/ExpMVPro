#!/usr/bin/env python3
"""
ExpMVPro v2.2 盲审视觉质检对账器 (Blind Vision Audit Reconciler)
- 防止主控或画图 Agent 生图后不看图、靠提示词“脑补通过”。
- 读取完全脱敏的 Worker-Blind-Auditor 输出 (*_vision_audit.json)，
  在 Python 中与 image_manifest.json 预期规格做确定性对账。
- 任一资产不通过即写回 reconcile_status="FAIL" 并退出非零状态码 (sys.exit(2))。
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List


def resolve_audit_path(asset_path: Path, audit_dir: Path | None) -> Path:
    if audit_dir is not None:
        cand = audit_dir / f"{asset_path.stem}_vision_audit.json"
        if cand.exists():
            return cand
    return asset_path.with_name(f"{asset_path.stem}_vision_audit.json")


def reconcile_single(asset_spec: Dict[str, Any], audit_data: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    aid = asset_spec.get("asset_id", "unknown")
    atype = asset_spec.get("type", "")

    if audit_data.get("has_watermark_or_garbled_text", False):
        errors.append(f"[{aid}] 检测到水印或乱码文字。")
    if audit_data.get("has_severe_cropping", False):
        errors.append(f"[{aid}] 检测到角色/主体边缘严重裁切残缺。")

    if atype == "background":
        if audit_data.get("has_character", False):
            errors.append(f"[{aid}] 背景图中误出现了人物/角色，违反物理拆层契约。")
        persp = audit_data.get("perspective_type", "")
        if persp in ("steep_top_down", "fisheye_distorted"):
            errors.append(f"[{aid}] 背景透视过斜或大广角畸变 ({persp})，无法稳定站立或就坐。")
        if not audit_data.get("has_flat_walkable_ground", True) and not audit_data.get("has_horizontal_seat_or_desk", False):
            errors.append(f"[{aid}] 背景缺乏平坦可站立地面或水平桌面。")

    elif atype in ("character_keyframe", "sprite_strip"):
        expected_frames = int(asset_spec.get("expected_frame_count", 3 if atype == "sprite_strip" else 1))
        detected_frames = int(audit_data.get("detected_frame_count", -1))
        if detected_frames != expected_frames:
            errors.append(f"[{aid}] 动作帧数不符：预期 {expected_frames} 帧，盲审实测 {detected_frames} 帧。")

        phys = asset_spec.get("physical_state", "grounded")
        pose = audit_data.get("pose_category", "other")
        if phys == "seated" and pose not in ("seated", "other"):
            errors.append(f"[{aid}] 预期为坐姿 (seated)，但盲审识别为 {pose}。")
        elif phys == "airborne" and pose not in ("airborne", "other"):
            errors.append(f"[{aid}] 预期为腾空 (airborne)，但盲审识别为 {pose}。")

        if asset_spec.get("prop_contact_mode") == "merged_in_char" and asset_spec.get("expected_held_prop"):
            held = audit_data.get("held_props", [])
            if not held:
                errors.append(f"[{aid}] 接触道具模式为 merged_in_char，但盲审未检测到手持道具。")

    elif atype == "detached_prop":
        if audit_data.get("background_type") == "complex_scene":
            errors.append(f"[{aid}] 脱离道具必须生成在纯白/纯绿/透明底上，不能带复杂背景。")

    return errors


def run_reconcile(manifest_path: Path, audit_dir: Path | None) -> int:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = manifest.get("assets", [])
    if not assets:
        print("[VisionAudit] Warning: image_manifest.json 中没有任何资产记录。", file=sys.stderr)
        return 0

    all_errors: List[str] = []
    passed = 0
    failed = 0

    for spec in assets:
        aid = spec.get("asset_id", "unknown")
        file_rel = spec.get("output_path") or spec.get("file_path") or spec.get("asset")
        if not file_rel:
            all_errors.append(f"[{aid}] manifest 缺少 file_path。")
            failed += 1
            continue

        asset_path = Path(file_rel)
        audit_path = resolve_audit_path(asset_path, audit_dir)
        if not audit_path.exists():
            all_errors.append(f"[{aid}] 缺少盲审验货单：{audit_path}（禁止跳过看图质检）。")
            failed += 1
            continue

        audit_data = json.loads(audit_path.read_text(encoding="utf-8"))
        errs = reconcile_single(spec, audit_data)
        if errs:
            audit_data["reconcile_status"] = "FAIL"
            audit_data["reconcile_errors"] = errs
            all_errors.extend(errs)
            failed += 1
        else:
            audit_data["reconcile_status"] = "PASS"
            audit_data["reconcile_errors"] = []
            passed += 1

        audit_path.write_text(json.dumps(audit_data, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"[VisionAudit] 对账完成：PASS={passed}, FAIL={failed}")
    if all_errors:
        for e in all_errors:
            print(f"  - {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ExpMVPro v2.2 Blind Vision Audit Reconciler")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("reconcile", help="Reconcile blind vision audit JSONs against image_manifest.json")
    p_rec.add_argument("--manifest", type=Path, required=True, help="Path to image_manifest.json")
    p_rec.add_argument("--audit-dir", type=Path, default=None, help="Optional directory containing *_vision_audit.json")

    args = parser.parse_args()
    if args.cmd == "reconcile":
        sys.exit(run_reconcile(args.manifest, args.audit_dir))
