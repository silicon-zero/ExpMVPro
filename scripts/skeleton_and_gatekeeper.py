#!/usr/bin/env python3
"""
ExpMVPro v2.2 骨架生成器与门禁编译器 (Skeleton Generator, 2D Spatial & Vision Audit Gatekeeper)
1. generate: 根据过审的 image_manifest.json 与 2D scene_anchors.json，为每个镜头生成锁定槽位与强制断言的 shot.skeleton.json。
2. gate: 渲染前拦截 RL 偷懒（空槽位、微幅假动 amp_px<5、allow_static 滥用、角色双脚踩出 2D 可行走多边形、撞进障碍物、偏离透视缩放曲线、缺少盲审视觉验货单或门禁③未过审）。
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np


MIN_AMP_PX = 5.0

def resolve_final_pos(layer: Dict[str, Any]) -> Tuple[float, float]:
    pos = layer.get("pos", [960, 540])
    fx, fy = float(pos[0]), float(pos[1])
    for tr in layer.get("tracks", []):
        op = tr.get("op")
        if op == "pose_cut" and "pos" in tr:
            fx, fy = float(tr["pos"][0]), float(tr["pos"][1])
        elif op == "camera_pan":
            txy = tr.get("to_xy", [0, 0])
            fx += float(txy[0])
            fy += float(txy[1])
    return fx, fy



def interpolate_perspective_scale(y: float, curve: Dict[str, Any]) -> float:
    if not curve.get("enabled", False):
        return 1.0
    yf = float(curve.get("y_far", 700))
    yn = float(curve.get("y_near", 1050))
    sf = float(curve.get("scale_far", 0.65))
    sn = float(curve.get("scale_near", 1.0))
    if abs(yn - yf) < 1e-3:
        return sn
    t = max(0.0, min(1.0, (y - yf) / (yn - yf)))
    return sf + t * (sn - sf)


def _find_vision_audit(asset_str: str, audit_dir: Path | None) -> Path | None:
    p = Path(asset_str)
    candidates = [p.with_name(f"{p.stem}_vision_audit.json")]
    if audit_dir is not None:
        candidates.insert(0, audit_dir / f"{p.stem}_vision_audit.json")
    manifest_file = p.parent / "sprite_manifest.json"
    if manifest_file.exists():
        try:
            sm = json.loads(manifest_file.read_text(encoding="utf-8"))
            if sm.get("source_vision_audit"):
                candidates.append(Path(sm["source_vision_audit"]))
            if sm.get("source"):
                src_stem = Path(sm["source"]).stem
                candidates.append(p.parent.parent / f"{src_stem}_vision_audit.json")
                if audit_dir is not None:
                    candidates.append(audit_dir / f"{src_stem}_vision_audit.json")
        except Exception:
            pass
    for c in candidates:
        if c.exists():
            return c
    return None


def generate_skeleton(
    shot_id: str,
    scene_anchor: Dict[str, Any],
    manifest_assets: List[Dict[str, Any]],
    duration_sec: float,
    out_path: Path,
) -> None:
    char_assets = [a for a in manifest_assets if a.get("shot_id") == shot_id and a["type"] == "character_keyframe"]
    prop_assets = [a for a in manifest_assets if a.get("shot_id") == shot_id and a["type"] == "detached_prop"]

    spawn_xy = scene_anchor.get("default_spawn_xy")
    if not spawn_xy:
        walkable_legacy = scene_anchor.get("walkable_ground", {})
        spawn_xy = [960, walkable_legacy.get("default_ground_y", 900)]
    spawn_x, spawn_y = int(spawn_xy[0]), int(spawn_xy[1])
    rec_scale = round(interpolate_perspective_scale(spawn_y, scene_anchor.get("perspective_scale_curve", {})), 3)

    layers = [
        {
            "id": "L0_bg",
            "role": "background",
            "asset": scene_anchor["image_path"],
            "z": 0,
            "pos": [960, 540],
            "anchor": [0.5, 0.5],
            "tracks": [],
        }
    ]
    assertions = []

    if char_assets:
        phys_state = char_assets[0].get("physical_state", "grounded")
        layers.append(
            {
                "id": "L1_char_main",
                "role": "character",
                "physical_state": phys_state,
                "spatial_binding": {
                    "mode": "walkable_2d" if phys_state == "grounded" else ("seat" if phys_state == "seated" else "airborne"),
                    "recommended_scale": rec_scale,
                    "seat_id": None,
                },
                "asset_frames": ["__FILL_ASSET_PATH__" for _ in char_assets],
                "z": 10,
                "pos": [spawn_x, spawn_y],
                "scale": [rec_scale, rec_scale],
                "anchor": [0.5, 1.0],
                "tracks": [],
            }
        )
        assertions.append({"layer": "L1_char_main", "check": "has_position_variance", "window": [0.0, round(duration_sec, 2)], "min_std": 1.0, "_locked": True})

    for idx, prop in enumerate(prop_assets, start=1):
        lid = f"L{10 + idx}_{prop['asset_id']}"
        layers.append(
            {
                "id": lid,
                "role": "prop",
                "asset": "__FILL_ASSET_PATH__",
                "z": 15 + idx,
                "pos": [spawn_x, spawn_y - 120],
                "anchor": [0.5, 0.5],
                "tracks": [],
            }
        )
        assertions.append({"layer": lid, "check": "has_position_variance", "window": [0.0, round(duration_sec, 2)], "min_std": 2.0, "_locked": True})

    skeleton = {
        "shot_id": shot_id,
        "scene_id": scene_anchor["scene_id"],
        "grounding_route": scene_anchor.get("grounding_route", "unknown"),
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "duration_sec": duration_sec,
        "allow_static": False,
        "virtual_camera": {
            "zoom_from": 1.00,
            "zoom_to": 1.05,
            "pan_from_xy": [0, 0],
            "pan_to_xy": [0, 0],
            "easing": "linear",
        },
        "layers": layers,
        "global_tracks": [],
        "assertions": assertions,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(skeleton, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Skeleton] Generated locked 2D-grounded skeleton -> {out_path}")


def gate_check(
    shot_path: Path,
    scene_anchor: Dict[str, Any],
    require_vision_audit: bool = True,
    audit_dir: Path | None = None,
) -> List[str]:
    shot = json.loads(shot_path.read_text(encoding="utf-8"))
    errors: List[str] = []

    if not scene_anchor.get("human_review_gate_3_approved", False):
        errors.append("GATE_FAIL: scene_anchors.json 中 human_review_gate_3_approved 不为 true，背景空间测绘尚未过人工审核③。")

    if shot.get("allow_static", False) and shot.get("duration_sec", 0.0) > 0.5:
        errors.append("GATE_FAIL: 长于 0.5s 的镜头禁止将 allow_static 设为 true。")

    walkable_poly = scene_anchor.get("walkable_polygon", [])
    obs_polys = scene_anchor.get("obstacle_polygons", [])
    scale_curve = scene_anchor.get("perspective_scale_curve", {})
    walkable_legacy = scene_anchor.get("walkable_ground", {})
    seat_map = {s["seat_id"]: s for s in scene_anchor.get("seat_anchors", [])}

    for layer in shot.get("layers", []):
        lid = layer.get("id", "unknown")
        if "__FILL_ASSET_PATH__" in json.dumps(layer, ensure_ascii=False):
            errors.append(f"GATE_FAIL [{lid}]: 存在未填充的资产槽位 __FILL_ASSET_PATH__。")

        if require_vision_audit:
            asset_refs: List[str] = []
            if isinstance(layer.get("asset"), str) and layer["asset"] != "__FILL_ASSET_PATH__":
                asset_refs.append(layer["asset"])
            for fr in layer.get("asset_frames", []):
                if isinstance(fr, str) and fr != "__FILL_ASSET_PATH__":
                    asset_refs.append(fr)
            for aref in asset_refs:
                apath = _find_vision_audit(aref, audit_dir)
                if apath is None:
                    errors.append(f"GATE_FAIL [{lid}]: 资产 '{aref}' 缺少盲审视觉验货单 (*_vision_audit.json)，禁止跳过看图质检。")
                else:
                    adata = json.loads(apath.read_text(encoding="utf-8"))
                    if adata.get("reconcile_status") != "PASS":
                        errors.append(f"GATE_FAIL [{lid}]: 资产 '{aref}' 盲审对账状态为 {adata.get('reconcile_status')}，必须先重绘并通过盲审。")

        if layer.get("role") == "background":
            continue

        tracks = layer.get("tracks", [])
        if not tracks:
            errors.append(f"GATE_FAIL [{lid}]: 非背景图层没有任何动作轨道。")

        if layer.get("role") == "character" and shot.get("duration_sec", 0.0) >= 1.2 and not layer.get("allow_single_hold", False):
            frames_cnt = len(layer.get("asset_frames", []))
            has_cut = any(tr.get("op") in ("pose_cut", "sprite_swap", "sprite_cycle") for tr in tracks)
            if frames_cnt < 2 or not has_cut:
                errors.append(
                    f"GATE_FAIL [{lid}] (MISSING_RESULT_STATES_FAIL): 压缩视频要求动作镜至少包含 2-3 个结果状态帧 "
                    f"(起势/结束/后果) 与 pose_cut/sprite_swap 硬切，严禁单张立绘硬撑。"
                )

        for tr in tracks:
            if tr.get("op") == "beat_jitter" and tr.get("amp_px", 0.0) < MIN_AMP_PX:
                errors.append(f"GATE_FAIL [{lid}]: beat_jitter amp_px={tr.get('amp_px')} 低于视觉最小阈值 {MIN_AMP_PX}px（疑似假动偷懒）。")
            if layer.get("role") == "character" and tr.get("op") == "camera_pan":
                pan_dur = float(tr.get("end_sec", shot.get("duration_sec", 3.0))) - float(tr.get("start_sec", 0.0))
                if pan_dur > 0.35:
                    errors.append(
                        f"GATE_FAIL [{lid}] (FAKE_PROCESS_SLIDE_FAIL): 禁止用 camera_pan ({pan_dur:.2f}s) 线性平移角色假装走路/过程，"
                        f"请改用 pose_cut 在 [起势→命中→后果] 关键结果位置间踩拍硬切。"
                    )

        binding = layer.get("spatial_binding", {})
        mode = binding.get("mode")
        pos_x, pos_y = layer.get("pos", [960, 540])

        if mode in ("walkable_2d", "ground_y"):
            if len(walkable_poly) >= 3:
                poly_np = np.array(walkable_poly, dtype=np.int32)
                inside = cv2.pointPolygonTest(poly_np, (float(pos_x), float(pos_y)), False)
                if inside < 0:
                    errors.append(f"GATE_FAIL [{lid}]: 站立角色脚底 ({pos_x}, {pos_y}) 落在 2D 可行走多边形之外（悬空或切入墙体/障碍物）。")
            elif walkable_legacy:
                y_min = walkable_legacy.get("ground_y_min", 0)
                y_max = walkable_legacy.get("ground_y_max", 1080)
                if not (y_min <= pos_y <= y_max):
                    errors.append(f"GATE_FAIL [{lid}]: 站立角色 pos_y={pos_y} 超出可行走地面 [{y_min}, {y_max}]。")

            for obs in obs_polys:
                op = obs.get("polygon", [])
                if len(op) >= 3:
                    if cv2.pointPolygonTest(np.array(op, dtype=np.int32), (float(pos_x), float(pos_y)), False) >= 0:
                        errors.append(f"GATE_FAIL [{lid}]: 站立角色脚底 ({pos_x}, {pos_y}) 撞入障碍物 '{obs.get('label', obs.get('id'))}'。")

            if scale_curve.get("enabled"):
                expected_scale = interpolate_perspective_scale(pos_y, scale_curve)
                layer_scale = layer.get("scale", [1.0, 1.0])
                sx = float(layer_scale[0]) if isinstance(layer_scale, list) else float(layer_scale)
                if abs(sx - expected_scale) > 0.20:
                    errors.append(f"GATE_FAIL [{lid}]: 角色缩放 scale={sx:.2f} 与深度透视期望值 {expected_scale:.2f} 偏差过大（违反近大远小）。")

        elif mode == "seat":
            sid = binding.get("seat_id")
            if sid not in seat_map:
                errors.append(f"GATE_FAIL [{lid}]: 坐姿绑定了不存在的 seat_id='{sid}'。")
            else:
                sx, sy = seat_map[sid]["seat_xy"]
                if abs(pos_x - sx) > 25 or abs(pos_y - sy) > 25:
                    errors.append(f"GATE_FAIL [{lid}]: 坐姿坐标 [{pos_x}, {pos_y}] 偏离椅面锚点 [{sx}, {sy}] 超过 25px。")

        path_id = binding.get("path_id")
        if path_id:
            path_map = {p["path_id"]: p for p in scene_anchor.get("paths", [])}
            if path_id not in path_map:
                errors.append(f"GATE_FAIL [{lid}]: 绑定了不存在的 path_id='{path_id}'。")
            else:
                waypoints = path_map[path_id].get("waypoints", [])
                if waypoints:
                    end_x, end_y = waypoints[-1]
                    final_x, final_y = resolve_final_pos(layer)
                    if abs(final_x - end_x) > 40 or abs(final_y - end_y) > 40:
                        errors.append(f"GATE_FAIL [{lid}]: 路径 '{path_id}' 最终结果落点 ({final_x:.0f}, {final_y:.0f}) 未到达目标终点 ({end_x}, {end_y})。")

        socket_id = binding.get("socket_id")
        if socket_id:
            sock_map = {s["socket_id"]: s for s in scene_anchor.get("interaction_sockets", [])}
            if socket_id not in sock_map:
                errors.append(f"GATE_FAIL [{lid}]: 绑定了不存在的 socket_id='{socket_id}'。")
            else:
                sx, sy = sock_map[socket_id]["xy"]
                final_x, final_y = resolve_final_pos(layer)
                if abs(final_x - sx) > 45 or abs(final_y - sy) > 45:
                    errors.append(f"GATE_FAIL [{lid}]: 交互图层最终位置 ({final_x:.0f}, {final_y:.0f}) 未靠近交互点 '{socket_id}' ({sx}, {sy})。")

    # v2.5 视觉克制门禁：同屏主动运动元素 <= 3（显式标记 allow_dense_burst 的多体爆发镜头除外）
    active_primary = [
        ly for ly in shot.get("layers", [])
        if ly.get("role") not in ("background", "sticker") and len(ly.get("tracks", [])) > 0
    ]
    if len(active_primary) > 3 and not shot.get("allow_dense_burst", False):
        errors.append(f"GATE_FAIL: 同屏主动运动元素达到 {len(active_primary)} 个（上限 3 个），违反视觉克制原则；如确为多体同时爆发的镜头，请显式设置 allow_dense_burst=true。")

    # v2.5 呼吸感门禁：L3 全屏冲击（impact_flash / rgb_split）之间至少保留 4 帧呼吸停顿
    fps = int(shot.get("fps", 30))
    impact_frames = sorted(
        int(round(float(gt["at_sec"]) * fps))
        for gt in shot.get("global_tracks", [])
        if gt.get("op") in ("impact_flash", "rgb_split") and "at_sec" in gt
    )
    for i in range(1, len(impact_frames)):
        gap = impact_frames[i] - impact_frames[i - 1]
        if 0 < gap < 4:
            errors.append(f"GATE_FAIL: 相邻 L3 全屏冲击仅间隔 {gap} 帧，违反 impact 后至少留 4-6 帧呼吸停顿的规则。")

    if not shot.get("assertions"):
        errors.append("GATE_FAIL: assertions 为空，禁止无数学断言直接渲染。")

    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ExpMVPro v2.2 Skeleton Generator & Gatekeeper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate")
    p_gen.add_argument("--shot-id", required=True)
    p_gen.add_argument("--scene-anchor", type=Path, required=True)
    p_gen.add_argument("--manifest", type=Path, required=True)
    p_gen.add_argument("--duration", type=float, default=3.0)
    p_gen.add_argument("--out", type=Path, required=True)

    p_gate = sub.add_parser("gate")
    p_gate.add_argument("--shot", type=Path, required=True)
    p_gate.add_argument("--scene-anchor", type=Path, required=True)
    p_gate.add_argument("--audit-dir", type=Path, default=None)
    p_gate.add_argument("--skip-vision-audit", action="store_true", help="仅用于本地无图干跑调试")

    args = parser.parse_args()
    anchor_data = json.loads(args.scene_anchor.read_text(encoding="utf-8"))

    if args.cmd == "generate":
        manifest_data = json.loads(args.manifest.read_text(encoding="utf-8"))
        generate_skeleton(args.shot_id, anchor_data, manifest_data.get("assets", []), args.duration, args.out)
    elif args.cmd == "gate":
        errs = gate_check(
            args.shot,
            anchor_data,
            require_vision_audit=not args.skip_vision_audit,
            audit_dir=args.audit_dir,
        )
        if errs:
            for e in errs:
                print(e, file=sys.stderr)
            sys.exit(2)
        print(f"[Gatekeeper] PASSED: {args.shot}")
