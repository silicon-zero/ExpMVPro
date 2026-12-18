#!/usr/bin/env python3
"""
ExpMVPro Deterministic Python Shot Compositor (OpenCV / NumPy -> FFmpeg Pipe)
- Executes declarative shot.json strictly via fixed motion primitives (no silent skipping).
- Streams raw RGBA frames directly to FFmpeg with BT.709 metadata.
- Emits render_trace.json, verifies mathematical anti-laziness assertions, and exports
  an audit_filmstrip.png contact sheet of key action frames.
"""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np


def ease(t: float, mode: str = "linear") -> float:
    t = max(0.0, min(1.0, t))
    if mode == "snap_out":
        return 1.0 - math.pow(1.0 - t, 4.0)
    if mode == "whip_in":
        return math.pow(t, 3.0)
    if mode == "back_out":
        c1 = 1.70158
        c3 = c1 + 1.0
        return 1.0 + c3 * math.pow(t - 1.0, 3.0) + c1 * math.pow(t - 1.0, 2.0)
    return t


def underdamped_spring_decay(dt: float, stiffness: float = 280.0, damping: float = 14.0, mass: float = 0.8) -> float:
    """Returns impulse decay envelope: starts at 1.0 at dt=0 and oscillates toward 0.0."""
    if dt < 0.0:
        return 0.0
    wn = math.sqrt(max(1e-6, stiffness / mass))
    zeta = damping / (2.0 * math.sqrt(max(1e-6, stiffness * mass)))
    if zeta < 1.0:
        wd = wn * math.sqrt(1.0 - zeta * zeta)
        env = math.exp(-zeta * wn * dt)
        return env * (math.cos(wd * dt) + (zeta / math.sqrt(1.0 - zeta * zeta)) * math.sin(wd * dt))
    return math.exp(-wn * dt) * (1.0 + wn * dt)


def underdamped_spring_step(dt: float, stiffness: float = 300.0, damping: float = 12.0, mass: float = 0.8) -> float:
    """Returns step response: rises from 0.0 toward 1.0 with slight overshoot."""
    if dt < 0.0:
        return 0.0
    return max(0.0, 1.0 - underdamped_spring_decay(dt, stiffness, damping, mass))


def load_rgba(path: Path) -> np.ndarray:
    if not path.exists():
        raise FileNotFoundError(f"Missing required layer asset: {path}")
    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError(f"Failed to decode image asset: {path}")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        alpha = np.full((img.shape[0], img.shape[1], 1), 255, dtype=np.uint8)
        img = np.concatenate([img, alpha], axis=2)
    return img


def apply_directional_blur(img: np.ndarray, blur_x: float, blur_y: float) -> np.ndarray:
    kx = int(round(blur_x))
    ky = int(round(blur_y))
    out = img
    if kx >= 2:
        k = kx if kx % 2 == 1 else kx + 1
        kernel = np.zeros((1, k), dtype=np.float32)
        kernel[0, :] = 1.0 / k
        out = cv2.filter2D(out, -1, kernel, borderType=cv2.BORDER_CONSTANT)
    if ky >= 2:
        k = ky if ky % 2 == 1 else ky + 1
        kernel = np.zeros((k, 1), dtype=np.float32)
        kernel[:, 0] = 1.0 / k
        out = cv2.filter2D(out, -1, kernel, borderType=cv2.BORDER_CONSTANT)
    return out


def composite_layer(
    canvas_bgr: np.ndarray,
    sprite_bgra: np.ndarray,
    pos: Tuple[float, float],
    anchor: Tuple[float, float],
    scale_x: float,
    scale_y: float,
    rot_deg: float,
    opacity: float,
    blend: str = "normal",
    blur_x: float = 0.0,
    blur_y: float = 0.0,
    dim_factor: float = 1.0,
    blur_sigma: float = 0.0,
) -> None:
    if opacity <= 0.001 or abs(scale_x) < 1e-4 or abs(scale_y) < 1e-4:
        return

    src = sprite_bgra
    if blur_sigma > 0.2:
        src = cv2.GaussianBlur(src, (0, 0), sigmaX=blur_sigma, sigmaY=blur_sigma)
    if blur_x >= 2.0 or blur_y >= 2.0:
        src = apply_directional_blur(src, blur_x, blur_y)

    sh, sw = src.shape[:2]
    ax = anchor[0] * sw
    ay = anchor[1] * sh
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)

    # M = T(pos) * R(rot) * S(scale_x, scale_y) * T(-anchor)
    m00 = c * scale_x
    m01 = -s * scale_y
    m10 = s * scale_x
    m11 = c * scale_y
    tx = pos[0] - (m00 * ax + m01 * ay)
    ty = pos[1] - (m10 * ax + m11 * ay)
    mat = np.array([[m00, m01, tx], [m10, m11, ty]], dtype=np.float32)

    ch, cw = canvas_bgr.shape[:2]
    corners = np.array([[0, 0, 1], [sw, 0, 1], [0, sh, 1], [sw, sh, 1]], dtype=np.float32)
    tc = corners @ mat.T
    x0 = max(0, int(math.floor(tc[:, 0].min())) - 2)
    y0 = max(0, int(math.floor(tc[:, 1].min())) - 2)
    x1 = min(cw, int(math.ceil(tc[:, 0].max())) + 2)
    y1 = min(ch, int(math.ceil(tc[:, 1].max())) + 2)
    if x1 <= x0 or y1 <= y0:
        return

    mat_roi = mat.copy()
    mat_roi[0, 2] -= x0
    mat_roi[1, 2] -= y0
    warped = cv2.warpAffine(
        src,
        mat_roi,
        (x1 - x0, y1 - y0),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )

    fg_bgr = warped[:, :, :3].astype(np.float32) * float(dim_factor)
    alpha = (warped[:, :, 3:4].astype(np.float32) / 255.0) * max(0.0, min(1.0, opacity))
    roi = canvas_bgr[y0:y1, x0:x1].astype(np.float32)

    if blend == "add":
        blended = np.clip(roi + fg_bgr * alpha, 0.0, 255.0)
    elif blend == "screen":
        screened = 255.0 - ((255.0 - roi) * (255.0 - fg_bgr) / 255.0)
        blended = roi * (1.0 - alpha) + screened * alpha
    else:
        blended = roi * (1.0 - alpha) + fg_bgr * alpha

    canvas_bgr[y0:y1, x0:x1] = np.clip(blended, 0.0, 255.0).astype(np.uint8)


def evaluate_layer_state(layer: Dict[str, Any], frame_idx: int, t: float, fps: int, duration: float) -> Dict[str, Any]:
    pos = layer.get("pos", [960.0, 540.0])
    state = {
        "x": float(pos[0]),
        "y": float(pos[1]),
        "scale_x": float(layer["scale"][0]) if isinstance(layer.get("scale"), list) else float(layer.get("scale", 1.0)),
        "scale_y": float(layer["scale"][1]) if isinstance(layer.get("scale"), list) else float(layer.get("scale", 1.0)),
        "rot_deg": float(layer.get("rot_deg", 0.0)),
        "opacity": float(layer.get("initial_opacity", 1.0)),
        "frame_idx": int(layer.get("initial_frame", 0)),
        "blur_x": 0.0,
        "blur_y": 0.0,
        "dim_factor": 1.0,
        "blur_sigma": 0.0,
    }

    for tr in layer.get("tracks", []):
        op = tr["op"]

        if op == "camera_zoom":
            s_t = float(tr.get("start_sec", 0.0))
            e_t = float(tr.get("end_sec", duration))
            p = ease((t - s_t) / max(1e-6, e_t - s_t), tr.get("easing", "linear"))
            val = float(tr["from"]) + (float(tr["to"]) - float(tr["from"])) * p
            state["scale_x"] *= val
            state["scale_y"] *= val

        elif op == "camera_pan":
            s_t = float(tr.get("start_sec", 0.0))
            e_t = float(tr.get("end_sec", duration))
            p = ease((t - s_t) / max(1e-6, e_t - s_t), tr.get("easing", "linear"))
            fxy = tr.get("from_xy", [0.0, 0.0])
            txy = tr.get("to_xy", [0.0, 0.0])
            state["x"] += fxy[0] + (txy[0] - fxy[0]) * p
            state["y"] += fxy[1] + (txy[1] - fxy[1]) * p

        elif op == "beat_jitter":
            dur = float(tr.get("duration_sec", 0.25))
            amp = float(tr.get("amp_px", 3.0))
            rot_amp = float(tr.get("rot_deg", 0.0))
            flip_n = max(1, int(tr.get("flip_every_frames", 2)))
            for bt in tr.get("on_beats", []):
                dt = t - float(bt)
                if 0.0 <= dt <= dur:
                    sign = 1.0 if ((frame_idx // flip_n) % 2 == 0) else -1.0
                    decay = 1.0 - (dt / dur) * 0.35
                    state["x"] += sign * amp * decay
                    state["y"] += (-sign) * amp * 0.4 * decay
                    state["rot_deg"] += sign * rot_amp * decay

        elif op == "ballistic_yeet":
            at = float(tr["at_sec"])
            if t >= at:
                dt = t - at
                vx = float(tr.get("vx", 1800.0))
                vy = float(tr.get("vy", -600.0))
                g = float(tr.get("gravity", 2500.0))
                rps = float(tr.get("rot_deg_per_sec", 720.0))
                state["x"] += vx * dt
                state["y"] += vy * dt + 0.5 * g * dt * dt
                state["rot_deg"] += rps * dt
                state["blur_x"] = max(state["blur_x"], min(28.0, abs(vx) * 0.01))

        elif op == "sprite_swap":
            if t >= float(tr["at_sec"]):
                state["frame_idx"] = int(tr["frame_idx"])

        elif op == "pose_cut":
            at = float(tr["at_sec"])
            if t >= at:
                if "frame_idx" in tr:
                    state["frame_idx"] = int(tr["frame_idx"])
                if "pos" in tr:
                    state["x"] = float(tr["pos"][0])
                    state["y"] = float(tr["pos"][1])
                if "scale" in tr:
                    sc = tr["scale"]
                    if isinstance(sc, list):
                        state["scale_x"] = float(sc[0])
                        state["scale_y"] = float(sc[1])
                    else:
                        state["scale_x"] = float(sc)
                        state["scale_y"] = float(sc)
                if "rot_deg" in tr:
                    state["rot_deg"] = float(tr["rot_deg"])
                sq = tr.get("squash_spring")
                if sq:
                    dt = t - at
                    w = underdamped_spring_decay(
                        dt,
                        float(sq.get("stiffness", 300.0)),
                        float(sq.get("damping", 13.0)),
                        float(sq.get("mass", 0.8)),
                    )
                    state["scale_x"] *= 1.0 + (float(sq.get("scale_x", 1.12)) - 1.0) * w
                    state["scale_y"] *= 1.0 + (float(sq.get("scale_y", 0.86)) - 1.0) * w

        elif op == "sprite_cycle":
            s_t = float(tr.get("start_sec", 0.0))
            e_t = float(tr.get("end_sec", duration))
            if s_t <= t <= e_t:
                seq = tr.get("sequence", [0])
                sfps = float(tr.get("fps", 12.0))
                idx = int(math.floor((t - s_t) * sfps)) % len(seq)
                state["frame_idx"] = int(seq[idx])

        elif op == "spring_nudge":
            triggers = tr.get("on_beats", [tr["at_sec"]] if "at_sec" in tr else [])
            stiff = float(tr.get("stiffness", 280.0))
            damp = float(tr.get("damping", 14.0))
            mass = float(tr.get("mass", 0.8))
            for bt in triggers:
                dt = t - float(bt)
                if dt >= 0.0:
                    w = underdamped_spring_decay(dt, stiff, damp, mass)
                    state["x"] += float(tr.get("dx", 0.0)) * w
                    state["y"] += float(tr.get("dy", 0.0)) * w
                    if "scale_x" in tr:
                        state["scale_x"] *= 1.0 + (float(tr["scale_x"]) - 1.0) * w
                    if "scale_y" in tr:
                        state["scale_y"] *= 1.0 + (float(tr["scale_y"]) - 1.0) * w

        elif op == "parabolic_jump":
            s_t = float(tr["start_sec"])
            dur = float(tr["duration_sec"])
            if s_t <= t <= s_t + dur:
                p = (t - s_t) / max(1e-6, dur)
                hang_p = (int(tr.get("apex_hang_frames", 3)) / fps) / max(1e-6, dur)
                half_hang = min(0.25, hang_p * 0.5)
                if p < 0.5 - half_hang:
                    u = p / max(1e-6, 0.5 - half_hang)
                    arc = 1.0 - (1.0 - u) ** 2
                elif p <= 0.5 + half_hang:
                    arc = 1.0
                else:
                    u = (p - (0.5 + half_hang)) / max(1e-6, 0.5 - half_hang)
                    arc = 1.0 - u ** 2
                state["y"] += float(tr.get("peak_offset_px", -160.0)) * arc
                ls = tr.get("liftoff_scale", [0.92, 1.10])
                lift_w = math.exp(-p * 6.0)
                state["scale_x"] *= 1.0 + (ls[0] - 1.0) * lift_w
                state["scale_y"] *= 1.0 + (ls[1] - 1.0) * lift_w
                state["rot_deg"] += float(tr.get("apex_rot_deg", 5.0)) * arc

        elif op == "delayed_pop":
            triggers = tr.get("on_beats", [tr["at_sec"]] if "at_sec" in tr else [])
            lag_s = int(tr.get("lag_frames", 2)) / fps
            hold_s = float(tr.get("hold_sec", 0.35))
            stiff = float(tr.get("stiffness", 300.0))
            damp = float(tr.get("damping", 10.0))
            mass = float(tr.get("mass", 0.8))
            best_op = 0.0
            best_sc = 1.0
            for bt in triggers:
                dt = t - (float(bt) + lag_s)
                if 0.0 <= dt <= hold_s:
                    sc = underdamped_spring_step(dt, stiff, damp, mass)
                    fade = 1.0 if dt < hold_s * 0.78 else max(0.0, (hold_s - dt) / (hold_s * 0.22))
                    if fade > best_op:
                        best_op = fade
                        best_sc = max(0.05, sc)
            state["opacity"] = best_op
            state["scale_x"] *= best_sc
            state["scale_y"] *= best_sc

        elif op == "directional_blur":
            if float(tr["start_sec"]) <= t <= float(tr["end_sec"]):
                state["blur_x"] = max(state["blur_x"], float(tr.get("blur_x", 24.0)))
                state["blur_y"] = max(state["blur_y"], float(tr.get("blur_y", 0.0)))

        elif op == "dof_focus":
            s_t = float(tr["start_sec"])
            ramp_s = max(1, int(tr.get("ramp_frames", 4))) / fps
            if t >= s_t:
                p = min(1.0, (t - s_t) / ramp_s)
                dim = float(tr.get("dim_factor", 0.75))
                sigma = float(tr.get("blur_sigma", 10.0))
                state["dim_factor"] *= 1.0 + (dim - 1.0) * p
                state["blur_sigma"] = max(state["blur_sigma"], sigma * p)

        elif op == "opacity_ramp":
            s_t = float(tr["start_sec"])
            e_t = float(tr["end_sec"])
            if t >= s_t:
                p = min(1.0, (t - s_t) / max(1e-6, e_t - s_t))
                state["opacity"] = float(tr["from"]) + (float(tr["to"]) - float(tr["from"])) * p

    return state


def apply_global_tracks(canvas_bgr: np.ndarray, global_tracks: List[Dict[str, Any]], frame_idx: int, t: float, fps: int) -> np.ndarray:
    out = canvas_bgr
    h, w = out.shape[:2]
    for gt in global_tracks:
        op = gt["op"]
        if op == "particles":
            rng = np.random.default_rng(int(gt.get("seed", 42)))
            count = int(gt.get("count", 14))
            color = tuple(int(c) for c in gt.get("color_bgr", [220, 245, 255]))
            xs = rng.uniform(0, w, count)
            ys = rng.uniform(0, h, count)
            speeds = rng.uniform(25, 90, count)
            phases = rng.uniform(0, 2 * math.pi, count)
            radii = rng.integers(3, 8, count)
            for i in range(count):
                px = int((xs[i] + math.sin(t * 2.0 + phases[i]) * 24.0) % w)
                py = int((ys[i] - t * speeds[i]) % h)
                twinkle = 0.55 + 0.45 * math.sin(t * 6.0 + phases[i])
                r = max(2, int(radii[i] * twinkle))
                cv2.circle(out, (px, py), r, color, -1, lineType=cv2.LINE_AA)
                cv2.line(out, (px - r * 2, py), (px + r * 2, py), color, 1, lineType=cv2.LINE_AA)
                cv2.line(out, (px, py - r * 2), (px, py + r * 2), color, 1, lineType=cv2.LINE_AA)
        elif op == "rgb_split":
            start_f = int(round(float(gt["at_sec"]) * fps))
            dur_f = int(gt.get("duration_frames", 2))
            if start_f <= frame_idx < start_f + dur_f:
                off = int(gt.get("offset_px", 6))
                shifted = out.copy()
                shifted[:, off:, 2] = out[:, :-off, 2]
                shifted[:, :-off, 0] = out[:, off:, 0]
                out = shifted
        elif op == "impact_flash":
            start_f = int(round(float(gt["at_sec"]) * fps))
            dur_f = int(gt.get("duration_frames", 1))
            if start_f <= frame_idx < start_f + dur_f:
                opac = float(gt.get("opacity", 0.25))
                out = np.clip(out.astype(np.float32) * (1.0 - opac) + 255.0 * opac, 0, 255).astype(np.uint8)
    return out


def verify_assertions(spec: Dict[str, Any], trace: Dict[str, List[Dict[str, Any]]], fps: int) -> List[str]:
    failures: List[str] = []
    duration = float(spec["duration_sec"])

    if duration > 0.5 and not spec.get("allow_static", False):
        active_non_bg = [
            ly["id"]
            for ly in spec["layers"]
            if ly.get("role") != "background" and len(ly.get("tracks", [])) > 0
        ]
        if not active_non_bg:
            failures.append("ANTI_STATIC_FAIL: Shot > 0.5s has zero non-background animated tracks.")

    for a in spec.get("assertions", []):
        lid = a["layer"]
        chk = a["check"]
        if lid not in trace:
            failures.append(f"ASSERT_FAIL: Layer '{lid}' missing from render trace.")
            continue
        series = trace[lid]

        def at_frame(sec: float) -> Dict[str, Any]:
            idx = max(0, min(len(series) - 1, int(round(sec * fps))))
            return series[idx]

        if chk == "has_position_variance":
            t0, t1 = a["window"]
            f0 = max(0, int(round(t0 * fps)))
            f1 = min(len(series), int(round(t1 * fps)) + 1)
            xs = [series[i]["x"] for i in range(f0, f1)]
            ys = [series[i]["y"] for i in range(f0, f1)]
            std = float(np.std(xs) + np.std(ys))
            min_std = float(a.get("min_std", 0.2))
            if std < min_std:
                failures.append(f"ASSERT_FAIL: {lid} position variance {std:.3f} < {min_std} in {a['window']}")
        elif chk == "has_scale_variance":
            t0, t1 = a["window"]
            f0 = max(0, int(round(t0 * fps)))
            f1 = min(len(series), int(round(t1 * fps)) + 1)
            sxs = [series[i]["scale_x"] for i in range(f0, f1)]
            sys_ = [series[i]["scale_y"] for i in range(f0, f1)]
            std = float(np.std(sxs) + np.std(sys_))
            min_std = float(a.get("min_std", 0.005))
            if std < min_std:
                failures.append(f"ASSERT_FAIL: {lid} scale variance {std:.4f} < {min_std} in {a['window']}")
        elif chk == "opacity_gt":
            val = at_frame(a["at_sec"])["opacity"]
            if not (val > float(a["value"])):
                failures.append(f"ASSERT_FAIL: {lid} opacity {val:.3f} <= {a['value']} at {a['at_sec']}s")
        elif chk == "opacity_lt":
            val = at_frame(a["at_sec"])["opacity"]
            if not (val < float(a["value"])):
                failures.append(f"ASSERT_FAIL: {lid} opacity {val:.3f} >= {a['value']} at {a['at_sec']}s")
        elif chk == "frame_eq":
            val = at_frame(a["at_sec"])["frame_idx"]
            if val != int(a["value"]):
                failures.append(f"ASSERT_FAIL: {lid} frame_idx {val} != {a['value']} at {a['at_sec']}s")
        elif chk in ("x_gt", "x_lt", "y_gt", "y_lt"):
            axis, cmp_op = chk.split("_")
            val = at_frame(a["at_sec"])[axis]
            target = float(a["value"])
            ok = (val > target) if cmp_op == "gt" else (val < target)
            if not ok:
                failures.append(f"ASSERT_FAIL: {lid} {axis}={val:.1f} failed {chk} {target} at {a['at_sec']}s")

    return failures


def save_audit_filmstrip(captured: List[Tuple[float, np.ndarray]], out_path: Path, thumb_w: int = 384) -> None:
    if not captured:
        return
    thumbs = []
    for sec, bgr in captured:
        h, w = bgr.shape[:2]
        thumb_h = int(round(h * (thumb_w / w)))
        resized = cv2.resize(bgr, (thumb_w, thumb_h), interpolation=cv2.INTER_AREA)
        cv2.rectangle(resized, (0, 0), (140, 28), (0, 0, 0), -1)
        cv2.putText(resized, f"t={sec:.2f}s", (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2, cv2.LINE_AA)
        thumbs.append(resized)
    strip = np.concatenate(thumbs, axis=1)
    cv2.imwrite(str(out_path), strip)


def render_shot(spec_path: Path, out_dir: Path, base_dir: Path) -> None:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    width = int(spec.get("width", 1920))
    height = int(spec.get("height", 1080))
    fps = int(spec.get("fps", 30))
    duration = float(spec["duration_sec"])
    total_frames = max(1, int(round(duration * fps)))
    shot_id = spec.get("shot_id", spec_path.stem)

    layers_sorted = sorted(spec["layers"], key=lambda x: x.get("z", 0))
    loaded_assets: Dict[str, List[np.ndarray]] = {}
    for ly in layers_sorted:
        if "asset_frames" in ly:
            loaded_assets[ly["id"]] = [load_rgba(base_dir / p) for p in ly["asset_frames"]]
        elif "asset" in ly:
            loaded_assets[ly["id"]] = [load_rgba(base_dir / ly["asset"])]
        else:
            raise ValueError(f"Layer {ly['id']} missing 'asset' or 'asset_frames'.")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = out_dir / f"{shot_id}.mp4"

    audit_times = list(spec.get("audit_times_sec", []))
    if not audit_times:
        audit_times = [round(duration * r, 2) for r in (0.05, 0.25, 0.5, 0.75, 0.95)]
    audit_frame_map = {max(0, min(total_frames - 1, int(round(ts * fps)))): ts for ts in audit_times}

    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}",
        "-r", str(fps),
        "-i", "-",
        "-c:v", "libx264",
        "-crf", "16",
        "-preset", "medium",
        "-pix_fmt", "yuv420p",
        "-colorspace", "bt709",
        "-color_trc", "bt709",
        "-color_primaries", "bt709",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    trace: Dict[str, List[Dict[str, Any]]] = {ly["id"]: [] for ly in layers_sorted}
    captured_audit: List[Tuple[float, np.ndarray]] = []

    vcam = spec.get("virtual_camera") or {}
    vcam_enabled = bool(vcam)

    try:
        for f in range(total_frames):
            t = f / fps
            canvas = np.zeros((height, width, 3), dtype=np.uint8)

            cam_zoom = 1.0
            cam_pan_x, cam_pan_y = 0.0, 0.0
            cam_pivot_x, cam_pivot_y = width * 0.5, height * 0.5
            if vcam_enabled:
                p_cam = ease(t / max(1e-6, duration), vcam.get("easing", "linear"))
                zf = float(vcam.get("zoom_from", 1.0))
                zt = float(vcam.get("zoom_to", 1.0))
                cam_zoom = zf + (zt - zf) * p_cam
                pf = vcam.get("pan_from_xy", [0.0, 0.0])
                pt = vcam.get("pan_to_xy", [0.0, 0.0])
                cam_pan_x = float(pf[0]) + (float(pt[0]) - float(pf[0])) * p_cam
                cam_pan_y = float(pf[1]) + (float(pt[1]) - float(pf[1])) * p_cam
                piv = vcam.get("pivot", [cam_pivot_x, cam_pivot_y])
                cam_pivot_x, cam_pivot_y = float(piv[0]), float(piv[1])

            for ly in layers_sorted:
                lid = ly["id"]
                st = evaluate_layer_state(ly, f, t, fps, duration)
                frames_list = loaded_assets[lid]
                fidx = max(0, min(len(frames_list) - 1, st["frame_idx"]))
                st["frame_idx"] = fidx
                trace[lid].append(st)

                render_x, render_y = st["x"], st["y"]
                render_sx, render_sy = st["scale_x"], st["scale_y"]
                if vcam_enabled and not ly.get("ignore_camera", False):
                    render_x = cam_pivot_x + (render_x - cam_pivot_x) * cam_zoom + cam_pan_x
                    render_y = cam_pivot_y + (render_y - cam_pivot_y) * cam_zoom + cam_pan_y
                    render_sx *= cam_zoom
                    render_sy *= cam_zoom

                composite_layer(
                    canvas,
                    frames_list[fidx],
                    pos=(render_x, render_y),
                    anchor=tuple(ly.get("anchor", [0.5, 0.5])),
                    scale_x=render_sx,
                    scale_y=render_sy,
                    rot_deg=st["rot_deg"],
                    opacity=st["opacity"],
                    blend=ly.get("blend", "normal"),
                    blur_x=st["blur_x"],
                    blur_y=st["blur_y"],
                    dim_factor=st["dim_factor"],
                    blur_sigma=st["blur_sigma"],
                )

            canvas = apply_global_tracks(canvas, spec.get("global_tracks", []), f, t, fps)
            if f in audit_frame_map:
                captured_audit.append((audit_frame_map[f], canvas.copy()))
            assert proc.stdin is not None
            proc.stdin.write(canvas.tobytes())
    finally:
        if proc.stdin:
            proc.stdin.close()
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"FFmpeg failed (code {ret}):\n{stderr_bytes.decode('utf-8', errors='ignore')}")

    (out_dir / f"{shot_id}_trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
    save_audit_filmstrip(captured_audit, out_dir / f"{shot_id}_audit_filmstrip.png")

    failures = verify_assertions(spec, trace, fps)
    if failures:
        print("ASSERTION FAILURES:", file=sys.stderr)
        for msg in failures:
            print(f"  - {msg}", file=sys.stderr)
        sys.exit(2)

    print(f"OK: {out_mp4} ({total_frames} frames @ {fps}fps) | Assertions PASSED | Filmstrip saved.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ExpMVPro Deterministic Shot Compositor")
    parser.add_argument("shot_json", type=Path, help="Path to declarative shot.json")
    parser.add_argument("out_dir", type=Path, help="Output directory for shot MP4, trace, and filmstrip")
    parser.add_argument("--base-dir", type=Path, default=Path("."), help="Base directory for relative asset paths")
    args = parser.parse_args()
    render_shot(args.shot_json, args.out_dir, args.base_dir)
