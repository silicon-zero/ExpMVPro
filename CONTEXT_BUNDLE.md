# ExpMVPro v3.0 上下文打包（Context Bundle）

本文件完整打包了 ExpMVPro 从 v1.0 演进到 **v3.0（压缩结果动画底座）** 的核心哲学确立、错误修复清单、五层架构、物理因果与审美克制标准。

---

## 一、 v3.0 根本范式纠偏：压缩结果视频（Result-Only Compression）

### 1. 纠偏前后的目标差异
- **此前的误区**：把目标当成“用有限资产去模拟传统全动画的连续过程”（导致 AI 喜欢用 `camera_pan` 把一张静态立绘像纸片一样在地面上滑行，或者只画起手而漏掉后果）。
- **v3.0 确立的真实目标**：**用图片做出视频的压缩版本——只有动画的结果，没有动作过程**。
  - **三帧结果公式**：任何动词动作只渲染 **`S1_start`（开始起势）→ `S2_end_impact`（结束命中）→ `S3_consequence`（造成的后果/余波）**。中间过程由大脑自动脑补。

### 2. 针对旧目标错误做的全量修改
1. **`scripts/render_shot.py`**：新增 **`pose_cut`** 原语——在重音节拍瞬间完成 `frame_idx + pos + scale + rot_deg` 跳切，并支持落地/命中瞬间的 `squash_spring` 挤压回弹，彻底替代纸片平移。
2. **`scripts/skeleton_and_gatekeeper.py`**：
   - 新增 **`FAKE_PROCESS_SLIDE_FAIL`**：门禁直接拦截角色图层上 `> 0.35s` 的 `camera_pan` 假走路平移。
   - 新增 **`MISSING_RESULT_STATES_FAIL`**：强制长于 `1.2s` 的动作镜必须包含 `>= 2` 张结果帧与 `pose_cut`/`sprite_swap` 切换。
   - 修复 `path_id` / `socket_id` 校验逻辑，使其检查 **最终 `pose_cut` 落点** 是否真正到达目标终点（如正对终点大门、台座投放点）。
3. **5 个无记忆 Pass Skill（`references/passes/SKILL_P1 ~ P5`）**：全面重写为三态结果拆解与后果完整性终审，保留 **Pass 5 → Pass 2 多模态回流闭环** 与 **跨层不越界标注铁律**。
4. **`references/motion-kinetics-recipes.md` & `shot-dsl-schema.json`**：移除“连续 4 帧侧向跑循环”等过程模拟配方，替换为三帧结果硬切配方与 `pose_cut` 完整示例。

---

## 二、 历代演进核心能力保留清单（v2.0 ~ v2.5）

- **防 RL 偷懒与人工掌舵**：三道 `STOP-AND-WAIT` 人工审核门禁 + `10 秒测试段`先行门禁 + 骨架生成器/门禁编译器。
- **纯中文提示词与接触道具规则**：全中文生图提示词；手握接触道具合一（`merged_in_char`），脱离飞出物体拆层（`detached_rgba`）。
- **四路线 2D 空间测绘（`scripts/map_scene_anchors.py`）**：支持 `gemini_polygon`、`gemini_sam`、`grounded_sam`、`depth_pointcloud`（3D 伪点云 RANSAC + 近大远小缩放曲线），含 `paths` 与 `interaction_sockets`。
- **脱敏盲审子代理（`references/subagent-dispatch-protocol.md` + `scripts/vision_audit.py`）**：严禁传原提示词，看图出客观 JSON 后由 Python 确定性对账。
- **纯 CPU 中文人声对齐（`scripts/vocal_align_cpu.py`）**：`faster-whisper int8 small + wav2vec2` 对齐纯 `vocals` 干声 + Gemini 多模态纠偏。
- **审美克制与 20 条 QA（`references/aesthetic-restraint-and-qa.md`）**：L1/L2/L3 冲击预算、同屏主动运动 `<= 3`、L3 冲击后留 `4–6` 帧呼吸、禁用纯 `#000`/`#FFF`、每屏 `1–3` 字花字不压脸、人声 Ducking `2–3 dB`。
