#!/usr/bin/env python3
"""
ExpMVPro v2.0 序列图抠像、去色溢与分类锚点归一化
- 新增 auto_matte: 支持纯白底 / 纯绿幕自动抠图转 4 通道 RGBA。
- 新增 physical_state 分类对齐:
  * grounded: 脚底 y_max 锁死统一基线（不按全身高度缩放，防下蹲变大头）。
  * seated: 保留坐姿重心偏移，不强行压到脚底线。
  * airborne: 保留腾空离地高度偏移，禁止压回地面。
"""

import argparse
import json
from pathlib import Path
import cv2
import numpy as np


def auto_matte_to_rgba(img: np.ndarray, bg_mode: str = "auto") -> np.ndarray:
    if img.ndim == 3 and img.shape[2] == 4:
        return img
    bgr = img[:, :, :3]
    h, w = bgr.shape[:2]
    corner = bgr[0:10, 0:10].mean(axis=(0, 1))
    if bg_mode == "auto":
        if corner[1] > 200 and corner[0] < 80 and corner[2] < 80:
            bg_mode = "green"
        else:
            bg_mode = "white"

    if bg_mode == "green":
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        mask_bg = cv2.inRange(hsv, np.array([35, 80, 80]), np.array([85, 255, 255]))
    else:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        mask_bg = (gray > 242).astype(np.uint8) * 255

    alpha = 255 - mask_bg
    alpha = cv2.GaussianBlur(alpha, (3, 3), 0)
    return np.dstack([bgr, alpha])


def alpha_bleed_despill(rgba: np.ndarray, alpha_thresh: int = 245, radius: int = 5) -> np.ndarray:
    out = rgba.copy()
    alpha = out[:, :, 3]
    opaque_mask = alpha >= alpha_thresh
    edge_mask = (alpha > 0) & (alpha < alpha_thresh)
    if not np.any(edge_mask) or not np.any(opaque_mask):
        return out
    inpaint_mask = (~opaque_mask).astype(np.uint8) * 255
    inpainted_bgr = cv2.inpaint(out[:, :, :3], inpaint_mask, radius, cv2.INPAINT_TELEA)
    out[edge_mask, :3] = inpainted_bgr[edge_mask]
    out[alpha == 0, :3] = 0
    return out


def extract_sprite_boxes(alpha: np.ndarray, dilate_kernel: int = 15, min_area: int = 2500):
    binary = (alpha > 16).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (dilate_kernel, dilate_kernel))
    dilated = cv2.dilate(binary, kernel, iterations=1)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(dilated, connectivity=8)
    boxes = []
    for idx in range(1, num_labels):
        x, y, w, h, area = stats[idx]
        if area < min_area:
            continue
        crop_a = alpha[y : y + h, x : x + w]
        ys, xs = np.where(crop_a > 16)
        if len(xs) == 0:
            continue
        boxes.append((int(x + xs.min()), int(y + ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)))
    boxes.sort(key=lambda b: b[0])
    return boxes


def compute_lower_centroid_x(alpha_crop: np.ndarray, lower_fraction: float = 0.30) -> float:
    h, w = alpha_crop.shape
    start_y = max(0, int(h * (1.0 - lower_fraction)))
    band = (alpha_crop[start_y:, :] > 32).astype(np.float32)
    total = float(band.sum())
    if total < 1.0:
        return w * 0.5
    xs = np.arange(w, dtype=np.float32)[None, :]
    return float((band * xs).sum() / total)


def normalize_sheet(
    input_path: Path,
    output_dir: Path,
    physical_state: str = "grounded",
    bg_mode: str = "auto",
    dilate_kernel: int = 15,
    padding: int = 48,
    bottom_margin: int = 32,
):
    raw = cv2.imread(str(input_path), cv2.IMREAD_UNCHANGED)
    if raw is None:
        raise ValueError(f"Failed to read image: {input_path}")

    rgba = auto_matte_to_rgba(raw, bg_mode=bg_mode)
    cleaned = alpha_bleed_despill(rgba)
    boxes = extract_sprite_boxes(cleaned[:, :, 3], dilate_kernel=dilate_kernel)
    if not boxes:
        raise RuntimeError("No sprites detected.")

    crops = []
    max_left = max_right = max_h = 0
    for (x, y, w, h) in boxes:
        crop = cleaned[y : y + h, x : x + w]
        cx = compute_lower_centroid_x(crop[:, :, 3])
        max_left = max(max_left, int(np.ceil(cx)))
        max_right = max(max_right, int(np.ceil(w - cx)))
        max_h = max(max_h, h)
        crops.append((crop, cx, y))

    canvas_w = int(max(max_left, max_right) + padding) * 2
    canvas_h = int(max_h + padding + bottom_margin)
    floor_y = canvas_h - bottom_margin
    center_x = canvas_w // 2
    min_orig_y = min(c[2] for c in crops)

    output_dir.mkdir(parents=True, exist_ok=True)
    src_audit = input_path.with_name(f"{input_path.stem}_vision_audit.json")
    manifest = {
        "source": input_path.name,
        "source_vision_audit": src_audit.as_posix() if src_audit.exists() else None,
        "physical_state": physical_state,
        "canvas_size": [canvas_w, canvas_h],
        "anchor_px": [center_x, floor_y],
        "frames": [],
    }

    for idx, (crop, cx, orig_y) in enumerate(crops, start=1):
        h, w = crop.shape[:2]
        canvas = np.zeros((canvas_h, canvas_w, 4), dtype=np.uint8)
        paste_x = int(round(center_x - cx))
        if physical_state == "airborne":
            paste_y = max(0, min(canvas_h - h, padding + (orig_y - min_orig_y)))
        else:
            paste_y = int(floor_y - h)
        canvas[paste_y : paste_y + h, paste_x : paste_x + w] = crop

        fname = f"frame_{idx:02d}.png"
        cv2.imwrite(str(output_dir / fname), canvas)
        manifest["frames"].append({"file": fname, "native_bbox_wh": [int(w), int(h)], "lower_centroid_x": round(cx, 2)})

    (output_dir / "sprite_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Normalized ({physical_state}) {len(crops)} frames -> {output_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ExpMVPro v2.0 Sprite Cleaner & Normalizer")
    parser.add_argument("input", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--state", choices=["grounded", "seated", "airborne"], default="grounded")
    parser.add_argument("--bg-mode", choices=["auto", "white", "green", "rgba"], default="auto")
    args = parser.parse_args()
    normalize_sheet(args.input, args.output_dir, physical_state=args.state, bg_mode=args.bg_mode)
