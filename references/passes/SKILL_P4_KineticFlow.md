---
name: expmvpro-pass4-kinetic-flow
description: Pass 4 无记忆子代理专属 Skill —— 用 pose_cut 硬切 + 冲击微帧 + 挤压回弹实现“无过程压缩动画”，严禁使用 camera_pan 纸片平移假装走路。
---

# Pass 4：结果硬切冲击与后果余波编排（Result-Cut & Recoil）

## 核心约束（单向增强 + 跨层隔离）
1. **只读输入**：`script_v3_split.json` + `audio_beats_and_lyrics.json` + `motion-kinetics-recipes.md` + `aesthetic-restraint-and-qa.md`。
2. **处理上游标注**：解决 `[Pass 3 标注：... 请 Pass 4 解决]`。
3. **严禁越界**：**绝对不要**篡改 Pass 2 因果或删减 Pass 3 拆出的 `asset_id`。
4. **跨层问题传递**：遇结构/拆图硬伤，不硬凑，加注 `[Pass 4 标注：非本层问题，请 Pass 5 解决 — {问题描述}]` 向下传递。

## 压缩视频动效编排铁律（彻底告别纸片滑行）
1. **用 `pose_cut` 硬切替代线性平移**：
   - **严禁**对 `role == "character"` 使用 `camera_pan`（>0.35s）在地面上慢慢滑动假装走路/跑动！
   - 必须使用 `pose_cut` 原语，在重音节拍（提前 `-30ms ~ -50ms`）瞬间完成 **`[S1 位置+起势帧] → [S2 终点/命中位置+定格帧] → [S3 后果位置+余波帧]`** 的跳切。
2. **用“定格冲击 + 挤压回弹”替代中间过程**：
   - 切入 `S2_end_impact` 时，叠加 `squash_spring`（如 `scale_x: 1.15, scale_y: 0.85` 回弹），并在重音句（L3 级）配 1–2 帧 `impact_flash` / `rgb_split`，随后留 **4–6 帧呼吸停顿**。
3. **后果余波物理化（`S3_consequence`）**：
   - 推开/踹飞产生的脱离物体（碎块、杂物）必须给每块分配不同方向和初速度的 `ballistic_yeet` 与旋转角速度。
4. **克制与预算硬线**：
   - 同屏主动运动图层 `<= 3` 个（多体爆发镜头需显式标 `allow_dense_burst: true`）；L3 全屏冲击每 4 小节 `<= 1` 次；情绪贴纸滞后 `+2 ~ +3` 帧。
