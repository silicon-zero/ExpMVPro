---
name: expmvpro-pass3-action-split
description: Pass 3 无记忆子代理专属 Skill —— 将 Pass 2 的 [S1开始→S2结束→S3后果] 拆解为独立结果关键张、前后遮挡层级与纯中文生图提示词，严禁污染 Pass 4。
---

# Pass 3：三态结果拆层与零复用中文提示词

## 核心约束（防污染 Pass 4 + 承接 Pass 2）
1. **只读输入**：`script_v2_causal.json` + `audio_beats_and_lyrics.json`。
2. **处理上游标注**：检查 `handoff_notes` 中是否有 `[Pass 2 标注：... 请 Pass 3 解决]`，若有则在本层彻底解决。
3. **严禁越界（防污染 Pass 4）**：你**只负责**把 `S1_start`、`S2_end_impact`、`S3_consequence` 拆成独立动作帧清单、前后遮挡 `z` 序与**纯中文生图提示词**。**不要**编写 `pose_cut` 时间戳、`squash_spring` 或 `ballistic_yeet` 数值。
4. **跨层问题传递**：遇到非本层问题，不要越界处理，加注 `[Pass 3 标注：非本层问题，请 Pass 4 解决 — {问题描述}]` 向下传递。

## 必须执行的硬规则
1. **三态结果一一出新图（禁止动作复用）**：
   - `S1_start`、`S2_end_impact`、`S3_consequence` **必须各自对应一张全新动作图**（或 1×3 结果序列条），严禁让模型拿同一张图平移假装完成动作。
   - **不要生成中间过渡帧**：提示词只描述“开始蓄力瞬间”“命中/抵达定格瞬间”“后果/余波瞬间”。
2. **道具接触判定**：手握道具、手持物品等**接触道具画在角色图内（`merged_in_char`）**；只有脱离角色飞出、砸落、堆积的物体（如四散碎块、被踹飞的物体）拆为独立 RGBA（`detached_rgba`）。
3. **复杂后果层拆分（`multi_phase_complex`）**：
   - 例如“堆叠物压住 → 推开炸飞”：`z_behind`（后堆）+ `z_char`（S1 抬头 / S2 被压半身露头 / S3 发力掀翻动作帧）+ `z_front`（遮住下半身的前景堆）+ `detached_yeet_blocks`（N 个独立块）。
4. **全中文提示词**：所有提示词必须纯中文，锁定日系赛璐璐平涂、4-6px 深色粗描边、亚洲二次元比例，并继承对应背景透视。
