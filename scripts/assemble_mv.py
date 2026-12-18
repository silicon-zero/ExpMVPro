#!/usr/bin/env python3
"""
ExpMVPro Lossless Shot Assembler & Subtitles-Last Finalizer
- Concatenates atomic shot MP4s losslessly via FFmpeg concat demuxer (-c copy).
- Muxes full song audio, optionally burns ASS/SRT subtitles strictly last,
  and checks loudness with ebur128.
"""

import argparse
import subprocess
from pathlib import Path
from typing import List, Optional


def run_cmd(cmd: List[str]) -> str:
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{res.stderr}")
    return res.stderr


def assemble(
    shot_mp4s: List[Path],
    audio_path: Path,
    out_mp4: Path,
    subtitles: Optional[Path] = None,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    concat_txt = out_mp4.parent / "concat_list.txt"
    lines = [f"file '{p.resolve().as_posix()}'" for p in shot_mp4s]
    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

    stitched_mp4 = out_mp4.parent / "_stitched_silent.mp4"
    run_cmd([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_txt),
        "-c", "copy",
        str(stitched_mp4),
    ])

    cmd = [
        "ffmpeg", "-y",
        "-i", str(stitched_mp4),
        "-i", str(audio_path),
        "-map", "0:v:0",
        "-map", "1:a:0",
    ]
    if subtitles is not None:
        sub_escaped = subtitles.resolve().as_posix().replace(":", "\\:")
        cmd += [
            "-vf", f"subtitles='{sub_escaped}'",
            "-c:v", "libx264", "-crf", "16", "-preset", "medium",
            "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709",
        ]
    else:
        cmd += ["-c:v", "copy"]

    cmd += [
        "-c:a", "aac", "-b:a", "256k",
        "-shortest",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    run_cmd(cmd)

    ebur_log = run_cmd([
        "ffmpeg", "-i", str(out_mp4),
        "-af", "ebur128=peak=true",
        "-f", "null", "-",
    ])
    summary = [line.strip() for line in ebur_log.splitlines() if "I:" in line or "Peak:" in line]
    print(f"Assembled final MV -> {out_mp4}")
    if summary:
        print("Loudness audit:", " | ".join(summary[-4:]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Assemble ExpMVPro atomic shots into final MV.")
    parser.add_argument("--shots", nargs="+", type=Path, required=True, help="Ordered list of shot MP4 files")
    parser.add_argument("--audio", type=Path, required=True, help="Full song audio file")
    parser.add_argument("--out", type=Path, required=True, help="Final output MP4 path")
    parser.add_argument("--subtitles", type=Path, default=None, help="Optional ASS/SRT subtitles burned last")
    args = parser.parse_args()
    assemble(args.shots, args.audio, args.out, args.subtitles)
