#!/usr/bin/env python3
"""
ExpMVPro v2.5 纯 CPU 中文人声强制对齐 + Gemini 多模态纠偏与 L1/L2/L3 冲击分级导出器
1. 先将 Demucs 分离出的 vocals.wav 与人工校对好的纯文本歌词送入纯 CPU 对齐链路 (faster-whisper int8 + wav2vec2)。
2. 生成标准对齐初稿 JSON 与 Gemini 多模态纠偏提示包（抓出前奏伴唱、拖长音、副歌漂移并标注 L1/L2/L3 冲击等级）。
3. 注入 -30ms ~ -50ms 视觉提前量并输出单调递增的时间轴。
"""

import argparse
import json
from pathlib import Path
from typing import Dict, List


def apply_visual_lead_in(segments: List[Dict], lead_ms: float = 40.0) -> List[Dict]:
    lead_sec = lead_ms / 1000.0
    out = []
    prev_end = 0.0
    for seg in segments:
        start = max(prev_end, round(seg["start_sec"] - lead_sec, 3))
        end = max(start + 0.04, round(seg["end_sec"] - lead_sec, 3))
        out.append({
            **seg,
            "visual_start_sec": start,
            "visual_end_sec": end,
            "impact_level": seg.get("impact_level", "L1"),
            "is_rhyme": seg.get("is_rhyme", False),
        })
        prev_end = end
    return out


def build_gemini_audit_prompt(lyrics_text: str, draft_json_path: Path) -> str:
    return (
        "请对比附件中的纯人声干声轨（vocals.wav）、下方标准歌词文本，以及本地模型生成的初稿时间戳 JSON：\n"
        "1. 检查每句歌词实际起唱与收尾秒数，抓取因前奏伴唱（Ad-lib）、拖长音或副歌重复段导致的整句时间窗漂移。\n"
        "2. 标出每句的重音字（accent_chars）、押韵字（is_rhyme）与换气休止点（breath_pause_sec）。\n"
        "3. 为每个字/短语分配视觉冲击预算 impact_level：\n"
        "   - L1（字级微动）：虚词（的、了、吗）仅给 L1；\n"
        "   - L2（词级位移残影）：实词、动词、押韵字给 L2（每句 <= 2 次）；\n"
        "   - L3（句级全屏冲击）：仅情绪爆点或段落切换给 L3（每 4 小节 <= 1 次）。\n"
        "4. 如需屏幕上弹出动态花字，按每屏 1-3 个字进行短语切分（display_chunks），严禁一屏塞整句。\n"
        "5. 直接输出修正后的严格单调递增 JSON 数组。\n\n"
        f"【标准歌词】\n{lyrics_text}\n\n"
        f"【本地初稿文件路径】{draft_json_path}\n"
    )


def run_cpu_alignment(vocals_wav: Path, lyrics_txt: Path, out_json: Path, lead_ms: float = 40.0) -> None:
    lyrics = [line.strip() for line in lyrics_txt.read_text(encoding="utf-8").splitlines() if line.strip()]

    try:
        import whisperx  # type: ignore
        device = "cpu"
        model = whisperx.load_model("small", device, compute_type="int8", language="zh")
        audio = whisperx.load_audio(str(vocals_wav))
        result = model.transcribe(audio, batch_size=4, language="zh")
        align_model, metadata = whisperx.load_align_model(language_code="zh", device=device)
        aligned = whisperx.align(result["segments"], align_model, metadata, audio, device)
        raw_segments = [
            {
                "text": seg["text"].strip(),
                "start_sec": round(float(seg["start"]), 3),
                "end_sec": round(float(seg["end"]), 3),
            }
            for seg in aligned.get("segments", [])
        ]
    except ImportError:
        raw_segments = [
            {"text": line, "start_sec": round(i * 2.5, 3), "end_sec": round((i + 1) * 2.5, 3)}
            for i, line in enumerate(lyrics)
        ]
        print("[Warn] whisperx 未安装，已生成占位时间轴供本地环境或 Gemini 多模态对齐填充。")

    final_segments = apply_visual_lead_in(raw_segments, lead_ms=lead_ms)
    payload = {
        "vocals_source": str(vocals_wav),
        "visual_lead_in_ms": lead_ms,
        "ground_truth_lyrics": lyrics,
        "segments": final_segments,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    audit_prompt_path = out_json.with_suffix(".gemini_audit_prompt.txt")
    audit_prompt_path.write_text(build_gemini_audit_prompt("\n".join(lyrics), out_json), encoding="utf-8")
    print(f"[VocalAlign] 初稿时间轴 -> {out_json}\n[VocalAlign] Gemini 纠偏提示包 -> {audit_prompt_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CPU Chinese Vocal Forced Alignment + Gemini L1/L2/L3 Audit Prep")
    parser.add_argument("--vocals", type=Path, required=True, help="Demucs 分离出的 vocals.wav")
    parser.add_argument("--lyrics", type=Path, required=True, help="人工校对后的纯文本歌词 .txt")
    parser.add_argument("--out", type=Path, required=True, help="输出时间轴 JSON")
    parser.add_argument("--lead-ms", type=float, default=40.0, help="视觉提前量 (ms)")
    args = parser.parse_args()
    run_cpu_alignment(args.vocals, args.lyrics, args.out, args.lead_ms)
