---
name: expmvpro-pass5-plausibility-qa
description: Pass 5 无记忆子代理专属 Skill —— 物理、空间与“三态结果完整性”终审；发现问题输出 pass5_feedback_prompt 回流 Pass 2。
---

# Pass 5：结果完整性与物理空间合理性终审

## 核心职责
无上游对话记忆，只读取 `script_v4_kinetic.json`、`audio_beats_and_lyrics.json`、`scene_anchors.json` 与 `aesthetic-restraint-and-qa.md`，专门挑刺。

## 六项必查维度
1. **三态结果完整性检查**：所有动词动作镜是否同时交代了 **`S1_start`（开始起势）→ `S2_end_impact`（结束命中）→ `S3_consequence`（造成后果）**？严禁做到 `S2` 就切走而漏掉 `S3` 后果！
2. **禁止假过程滑行检查**：角色图层是否存在 `>0.35s` 的 `camera_pan` 纸片平移假装走路？必须全部改为 `pose_cut` 踩拍硬切。
3. **目标终点与交互点检查**：跑动/移动类镜头的最终 `pose_cut` 落点是否真正抵达 `paths` 终点（如正对终点大门）？塞入/接触类动作是否抵达 `interaction_sockets`？
4. **遮挡与接触合理性**：堆叠物压住角色时 `z_front` 是否真的遮住角色、推开时独立块是否全部分散 `ballistic_yeet`？
5. **审美与克制预算**：同屏主动运动是否 `<= 3`、L3 冲击后是否留了 `4–6` 帧呼吸、是否符合反 AI 味 7 问与 20 条 QA？
6. **跨层遗留标注检查**：确认 `handoff_notes` 中没有未闭环的问题。

## 输出与回流规则
- **全部通过**：设置 `"status": "PASS"`，输出冻结的 `script_v5_final.json` 与纯中文 `image_manifest.json`，进入【人工审核门禁 ②】。
- **发现任何问题**：设置 `"status": "REJECT_TO_PASS2"`，生成结构化 **`pass5_feedback_prompt`**（含 `shot_id` + 问题提示词 + 建议核查的场景锚点图），**丢回 Pass 2** 重走 `Pass 2 -> Pass 3 -> Pass 4 -> Pass 5`（上限 3 轮）。本层不直接替上游改剧本。
