#!/usr/bin/env python3
"""
ExpMVPro v2.1 多路线 2D 背景空间测绘与锚点标定器 (Multi-Route 2D Spatial Grounding)
支持 4 种可选路线（由用户/项目在门禁③前自选）：
  1. gemini_polygon  : 纯 Gemini 多模态输出归一化 [0..1000] 2D 可行走多边形与障碍物多边形（零本地模型依赖）
  2. gemini_sam      : Gemini 正负撒点 + MobileSAM/FastSAM（或外部传入 SAM mask）像素级贴边分割抽稀
  3. grounded_sam    : GroundingDINO + SAM 地面掩码减去障碍物掩码布尔差集
  4. depth_pointcloud: 单目深度图（Depth Anything V2 / MiDaS 或 .npy/16-bit PNG）反投影 3D 伪点云 +
                       RANSAC 地面平面拟合 + 法向量过滤 + 自动计算近大远小 perspective_scale_curve

统一输出：
  - scene_anchors.json（2D walkable_polygon + obstacle_polygons + perspective_scale_curve）
  - *_anchors_preview.png（红绿线与透视缩放标尺可视化图，供人工审核门禁③）
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np


def mask_to_polygon(mask: np.ndarray, epsilon_ratio: float = 0.008, min_area: int = 4000) -> List[List[int]]:
    """将二值掩码提取最大连通域并抽稀为 10-25 个顶点的 2D 多边形。"""
    bin_mask = (mask > 0).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    bin_mask = cv2.morphologyEx(bin_mask, cv2.MORPH_CLOSE, kernel)
    bin_mask = cv2.morphologyEx(bin_mask, cv2.MORPH_OPEN, kernel)

    contours, _ = cv2.findContours(bin_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return []
    largest = max(contours, key=cv2.contourArea)
    if cv2.contourArea(largest) < min_area:
        return []
    peri = cv2.arcLength(largest, True)
    approx = cv2.approxPolyDP(largest, epsilon_ratio * peri, True)
    return [[int(pt[0][0]), int(pt[0][1])] for pt in approx]


def extract_all_polygons(mask: np.ndarray, epsilon_ratio: float = 0.015, min_area: int = 1200) -> List[List[List[int]]]:
    """提取障碍物掩码中的所有多边形。"""
    bin_mask = (mask > 0).astype(np.uint8) * 255
    contours, _ = cv2.findContours(bin_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    polys = []
    for cnt in contours:
        if cv2.contourArea(cnt) < min_area:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, epsilon_ratio * peri, True)
        polys.append([[int(pt[0][0]), int(pt[0][1])] for pt in approx])
    return polys


def compute_default_spawn(poly: List[List[int]]) -> List[int]:
    if not poly:
        return [960, 900]
    pts = np.array(poly, dtype=np.float32)
    cx = int(np.mean(pts[:, 0]))
    cy = int(np.percentile(pts[:, 1], 65))
    return [cx, cy]


def build_gemini_polygon_anchors(
    scene_id: str,
    image_path: Path,
    w: int,
    h: int,
    gemini_json: Dict[str, Any],
) -> Dict[str, Any]:
    """路线 1：将 Gemini 输出的 [0..1000] 归一化多边形转为像素坐标。"""
    def norm_to_px(pts: List[List[float]]) -> List[List[int]]:
        return [[int(round(p[0] / 1000.0 * w)), int(round(p[1] / 1000.0 * h))] for p in pts]

    walkable = norm_to_px(gemini_json.get("walkable_polygon_norm", []))
    obstacles = []
    for idx, obs in enumerate(gemini_json.get("obstacle_polygons_norm", []), start=1):
        obstacles.append({
            "id": obs.get("id", f"obs_{idx:02d}"),
            "label": obs.get("label", "obstacle"),
            "polygon": norm_to_px(obs.get("polygon_norm", [])),
        })

    ys = [p[1] for p in walkable] if walkable else [int(h * 0.72), int(h * 0.98)]
    y_far, y_near = min(ys), max(ys)
    scale_curve = gemini_json.get("perspective_scale_curve", {
        "enabled": True,
        "y_far": y_far,
        "scale_far": gemini_json.get("scale_far", 0.65),
        "y_near": y_near,
        "scale_near": gemini_json.get("scale_near", 1.0),
        "source": "gemini_perspective_estimate",
    })

    return {
        "scene_id": scene_id,
        "image_path": image_path.as_posix(),
        "resolution": [w, h],
        "grounding_route": "gemini_polygon",
        "perspective": gemini_json.get("perspective", "平视/一点透视"),
        "walkable_polygon": walkable,
        "obstacle_polygons": obstacles,
        "perspective_scale_curve": scale_curve,
        "default_spawn_xy": compute_default_spawn(walkable),
        "seat_anchors": gemini_json.get("seat_anchors", []),
        "human_review_gate_3_approved": False,
    }


def build_mask_diff_anchors(
    route: str,
    scene_id: str,
    image_path: Path,
    w: int,
    h: int,
    floor_mask_path: Path,
    obstacle_mask_path: Optional[Path] = None,
    perspective_desc: str = "2D 掩码布尔差集提取",
) -> Dict[str, Any]:
    """路线 2/3：由 SAM / Grounded-SAM 掩码做地面减障碍物差集，抽稀为 2D 多边形。"""
    floor_mask = cv2.imread(str(floor_mask_path), cv2.IMREAD_GRAYSCALE)
    if floor_mask is None:
        raise FileNotFoundError(f"无法读取地面掩码: {floor_mask_path}")
    if floor_mask.shape[:2] != (h, w):
        floor_mask = cv2.resize(floor_mask, (w, h), interpolation=cv2.INTER_NEAREST)

    obstacles = []
    combined_mask = (floor_mask > 127).astype(np.uint8) * 255
    if obstacle_mask_path is not None and obstacle_mask_path.exists():
        obs_mask = cv2.imread(str(obstacle_mask_path), cv2.IMREAD_GRAYSCALE)
        if obs_mask is not None:
            if obs_mask.shape[:2] != (h, w):
                obs_mask = cv2.resize(obs_mask, (w, h), interpolation=cv2.INTER_NEAREST)
            combined_mask = cv2.bitwise_and(combined_mask, cv2.bitwise_not((obs_mask > 127).astype(np.uint8) * 255))
            for i, poly in enumerate(extract_all_polygons(obs_mask > 127), start=1):
                obstacles.append({"id": f"obs_{i:02d}", "label": "segmented_obstacle", "polygon": poly})

    walkable = mask_to_polygon(combined_mask)
    ys = [p[1] for p in walkable] if walkable else [int(h * 0.72), int(h * 0.98)]
    return {
        "scene_id": scene_id,
        "image_path": image_path.as_posix(),
        "resolution": [w, h],
        "grounding_route": route,
        "perspective": perspective_desc,
        "walkable_polygon": walkable,
        "obstacle_polygons": obstacles,
        "perspective_scale_curve": {
            "enabled": True,
            "y_far": min(ys),
            "scale_far": 0.65,
            "y_near": max(ys),
            "scale_near": 1.0,
            "source": f"{route}_bbox_heuristic",
        },
        "default_spawn_xy": compute_default_spawn(walkable),
        "seat_anchors": [],
        "human_review_gate_3_approved": False,
    }


def _load_depth_map(depth_path: Path, w: int, h: int) -> np.ndarray:
    if depth_path.suffix.lower() == ".npy":
        depth = np.load(str(depth_path)).astype(np.float32)
    else:
        raw = cv2.imread(str(depth_path), cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise FileNotFoundError(f"无法读取深度图: {depth_path}")
        if raw.ndim == 3:
            raw = raw[:, :, 0]
        depth = raw.astype(np.float32)
    if depth.shape[:2] != (h, w):
        depth = cv2.resize(depth, (w, h), interpolation=cv2.INTER_LINEAR)
    d_min, d_max = float(depth.min()), float(depth.max())
    if d_max - d_min < 1e-6:
        raise ValueError("深度图动态范围为 0，无法反投影 3D 点云。")
    # 归一化到 [0.5, 5.0] 伪米制深度（假定数值越大越远；若为视差图需先反转，此处假定标准深度）
    norm = (depth - d_min) / (d_max - d_min)
    return 0.8 + norm * 4.2


def fit_floor_plane_ransac(
    points_3d: np.ndarray,
    iters: int = 250,
    dist_thresh: float = 0.08,
    seed: int = 42,
) -> Tuple[np.ndarray, float, np.ndarray]:
    """在 3D 伪点云中通过 RANSAC 拟合法向量朝上的主地面平面 (n·p + d = 0)。"""
    rng = np.random.default_rng(seed)
    n_pts = points_3d.shape[0]
    best_inliers = np.zeros(n_pts, dtype=bool)
    best_normal = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    best_d = 0.0

    for _ in range(iters):
        idx = rng.choice(n_pts, size=3, replace=False)
        p0, p1, p2 = points_3d[idx[0]], points_3d[idx[1]], points_3d[idx[2]]
        normal = np.cross(p1 - p0, p2 - p0)
        norm_len = np.linalg.norm(normal)
        if norm_len < 1e-6:
            continue
        normal /= norm_len
        # 强制法向量 Y 分量朝上/朝下统一（图像坐标系 Y 向下，地面法向量 |ny| 应较大）
        if normal[1] < 0:
            normal = -normal
        if normal[1] < 0.70:
            continue
        d = -float(np.dot(normal, p0))
        dists = np.abs(points_3d @ normal + d)
        inliers = dists < dist_thresh
        if int(inliers.sum()) > int(best_inliers.sum()):
            best_inliers = inliers
            best_normal = normal
            best_d = d

    return best_normal, best_d, best_inliers


def build_depth_pointcloud_anchors(
    scene_id: str,
    image_path: Path,
    w: int,
    h: int,
    depth_path: Path,
    invert_depth: bool = False,
) -> Dict[str, Any]:
    """路线 4：单目深度图 -> 3D 伪点云 -> RANSAC 水平地面平面拟合 -> 透视缩放曲线自动测算。"""
    z_map = _load_depth_map(depth_path, w, h)
    if invert_depth:
        z_map = 5.8 - z_map

    fx = fy = float(max(w, h))
    cx, cy = w * 0.5, h * 0.5
    ys_grid, xs_grid = np.mgrid[0:h, 0:w].astype(np.float32)
    X = (xs_grid - cx) * z_map / fx
    Y = (ys_grid - cy) * z_map / fy
    Z = z_map

    # 仅在画面下半区采样拟合主地面点云（降低算力与天花板干扰）
    step = 8
    sub_X = X[h // 2 :: step, ::step].reshape(-1)
    sub_Y = Y[h // 2 :: step, ::step].reshape(-1)
    sub_Z = Z[h // 2 :: step, ::step].reshape(-1)
    sample_pts = np.stack([sub_X, sub_Y, sub_Z], axis=1)

    normal, d, inliers = fit_floor_plane_ransac(sample_pts)
    inlier_ratio = float(inliers.sum()) / max(1, len(sample_pts))

    # 全图投影点到拟合地面的距离掩码
    full_dist = np.abs(X * normal[0] + Y * normal[1] + Z * normal[2] + d)
    floor_mask = ((full_dist < 0.10) & (ys_grid >= h * 0.45)).astype(np.uint8) * 255

    walkable = mask_to_polygon(floor_mask)
    if walkable:
        wy = [p[1] for p in walkable]
        y_far, y_near = min(wy), max(wy)
    else:
        y_far, y_near = int(h * 0.68), int(h * 0.98)

    # 根据最远/最近地面像素点的深度比值自动计算近大远小缩放比
    z_far_vals = z_map[max(0, y_far - 5) : min(h, y_far + 5), :]
    z_near_vals = z_map[max(0, y_near - 5) : min(h, y_near + 5), :]
    z_far = float(np.median(z_far_vals)) if z_far_vals.size else 3.0
    z_near = float(np.median(z_near_vals)) if z_near_vals.size else 1.5
    scale_far = round(float(np.clip(z_near / max(0.1, z_far), 0.35, 0.95)), 2)

    return {
        "scene_id": scene_id,
        "image_path": image_path.as_posix(),
        "resolution": [w, h],
        "grounding_route": "depth_pointcloud",
        "perspective": "3D伪点云RANSAC自动拟合平面",
        "walkable_polygon": walkable,
        "obstacle_polygons": [],
        "perspective_scale_curve": {
            "enabled": True,
            "y_far": y_far,
            "scale_far": scale_far,
            "y_near": y_near,
            "scale_near": 1.0,
            "source": "auto_from_depth_z_ratio",
        },
        "default_spawn_xy": compute_default_spawn(walkable),
        "seat_anchors": [],
        "depth_meta": {
            "depth_map_path": depth_path.as_posix(),
            "plane_normal": [round(float(v), 3) for v in normal],
            "inlier_ratio": round(inlier_ratio, 3),
        },
        "human_review_gate_3_approved": False,
    }


def render_preview(image_path: Path, anchors: Dict[str, Any], out_preview: Path) -> None:
    """绘制 2D 可行走多边形、障碍物排除区、座位锚点与透视缩放标尺供 Gate ③ 人工审核。"""
    img = cv2.imread(str(image_path))
    if img is None:
        raise FileNotFoundError(f"无法读取背景图: {image_path}")
    overlay = img.copy()

    poly = anchors.get("walkable_polygon", [])
    if len(poly) >= 3:
        pts = np.array(poly, dtype=np.int32).reshape((-1, 1, 2))
        cv2.fillPoly(overlay, [pts], (60, 200, 80))
        img = cv2.addWeighted(overlay, 0.30, img, 0.70, 0)
        cv2.polylines(img, [pts], True, (0, 230, 80), 4, cv2.LINE_AA)

    for obs in anchors.get("obstacle_polygons", []):
        opts = np.array(obs.get("polygon", []), dtype=np.int32).reshape((-1, 1, 2))
        if len(opts) >= 3:
            obs_ov = img.copy()
            cv2.fillPoly(obs_ov, [opts], (40, 40, 230))
            img = cv2.addWeighted(obs_ov, 0.35, img, 0.65, 0)
            cv2.polylines(img, [opts], True, (0, 0, 255), 3, cv2.LINE_AA)

    for seat in anchors.get("seat_anchors", []):
        sx, sy = seat["seat_xy"]
        cv2.circle(img, (int(sx), int(sy)), 12, (255, 220, 0), -1)
        cv2.putText(img, seat["seat_id"], (int(sx) + 14, int(sy) - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 220, 0), 2)

    curve = anchors.get("perspective_scale_curve", {})
    if curve.get("enabled"):
        yf, sf = int(curve.get("y_far", 750)), curve.get("scale_far", 0.65)
        yn, sn = int(curve.get("y_near", 1020)), curve.get("scale_near", 1.0)
        cv2.line(img, (40, yf), (img.shape[1] - 40, yf), (0, 220, 255), 2, cv2.LINE_AA)
        cv2.putText(img, f"FAR y={yf} scale={sf}x", (50, max(30, yf - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 220, 255), 2)
        cv2.line(img, (40, yn), (img.shape[1] - 40, yn), (0, 180, 255), 2, cv2.LINE_AA)
        cv2.putText(img, f"NEAR y={yn} scale={sn}x", (50, max(30, yn - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 180, 255), 2)

    route = anchors.get("grounding_route", "unknown")
    cv2.putText(img, f"{anchors.get('scene_id')} [{route}]", (30, 45), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 3)
    out_preview.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_preview), img)
    print(f"[SpatialMapper] Preview saved -> {out_preview}")


def main() -> None:
    parser = argparse.ArgumentParser(description="ExpMVPro v2.1 Multi-Route 2D Spatial Grounding Mapper")
    parser.add_argument("--route", required=True, choices=["gemini_polygon", "gemini_sam", "grounded_sam", "depth_pointcloud"])
    parser.add_argument("--scene-id", required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-preview", type=Path, required=True)
    parser.add_argument("--gemini-json", type=Path, help="route=gemini_polygon 输入的归一化多边形 JSON")
    parser.add_argument("--floor-mask", type=Path, help="route=gemini_sam/grounded_sam 输入的地面掩码 PNG")
    parser.add_argument("--obstacle-mask", type=Path, help="route=gemini_sam/grounded_sam 输入的障碍物掩码 PNG")
    parser.add_argument("--depth-map", type=Path, help="route=depth_pointcloud 输入的深度图 (.npy 或 16-bit/8-bit PNG)")
    parser.add_argument("--invert-depth", action="store_true", help="若输入的是视差图（越近越大），启用反转")
    args = parser.parse_args()

    img = cv2.imread(str(args.image))
    if img is None:
        raise FileNotFoundError(f"无法读取背景图: {args.image}")
    h, w = img.shape[:2]

    if args.route == "gemini_polygon":
        if not args.gemini_json:
            raise ValueError("gemini_polygon 路线必须提供 --gemini-json")
        gdata = json.loads(args.gemini_json.read_text(encoding="utf-8"))
        anchors = build_gemini_polygon_anchors(args.scene_id, args.image, w, h, gdata)
    elif args.route in ("gemini_sam", "grounded_sam"):
        if not args.floor_mask:
            raise ValueError(f"{args.route} 路线必须提供 --floor-mask")
        anchors = build_mask_diff_anchors(args.route, args.scene_id, args.image, w, h, args.floor_mask, args.obstacle_mask)
    elif args.route == "depth_pointcloud":
        if not args.depth_map:
            raise ValueError("depth_pointcloud 路线必须提供 --depth-map")
        anchors = build_depth_pointcloud_anchors(args.scene_id, args.image, w, h, args.depth_map, args.invert_depth)
    else:
        raise ValueError(f"Unsupported route: {args.route}")

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(anchors, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[SpatialMapper] Anchors JSON saved -> {args.out_json}")
    render_preview(args.image, anchors, args.out_preview)


if __name__ == "__main__":
    main()
