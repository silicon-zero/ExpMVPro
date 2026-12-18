---
name: expmvpro-pass1-skeleton
description: Pass 1 无记忆子代理专属 Skill —— 只搭建时间、节拍、场景与主线任务骨架。严禁越界编写动作拆分、生图提示词或动效参数。
---

# Pass 1：粗骨架搭建（Skeleton Only）

## 核心约束（防污染与单向膨胀）
1. **无记忆独立执行**：你没有任何历史对话记忆，只读取 `audio_beats_and_lyrics.json` 与 `world_continuity.json`。
2. **职责严格限定**：你**只负责**按节拍网格与歌词气口切分 2–6 秒的原子镜头，确定 `shot_id`、`t_start`、`t_end`、`scene_id`、对应歌词、情绪基调及三轨分类（`literal <= 30%` / `subtext_persona >= 40%` / `kinetic_bridge >= 30%`）。
3. **严禁越界**：**绝对不要**写具体肢体动作拆解、**不要**写生图提示词、**不要**写粒子/弹簧/坐标参数。
4. **跨层问题传递规则**：若输入中存在不属于本层（时间切分与场景指派）的问题，**不要修改或干预**，直接在对应镜头的 `handoff_notes` 中加注：`[Pass 1 标注：非本层问题，请 Pass 2 解决 — {问题描述}]`，本层无问题则直接向下传递。

## 输出契约：`script_v1_skeleton.json`
每镜必须包含：
- `shot_id`, `t_start`, `t_end`, `duration_sec`
- `scene_id`, `lyric_line`, `track_type` (`literal` / `subtext_persona` / `kinetic_bridge`)
- `main_goal`（一句话概括这一镜叙事目标）
- `handoff_notes`: `[]`（用于向下传递跨层标注）
