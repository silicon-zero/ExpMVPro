---
name: expmvpro-v3.0
description: ExpMVPro v3.0 — “压缩结果叙事（只画开始起势→结束命中→造成后果，无中间动作过程）”的 2D 角色动画 MV 五层并行多智能体工作流。集成 5 轮串行无记忆剧本迭代（Pass5→Pass2 多模态回流）、L1/L2/L3 审美克制预算、四路线 2D 空间测绘（含路径与交互点）、10 秒测试段先行门禁、脱敏盲审子代理与 pose_cut 确定性合成引擎。
---

# ExpMVPro v3.0（压缩结果动画 + 五轮无记忆 CoT + 强制子代理并发）

## 核心目标定义（First Principle）
**我们的目标是用图片做出一个“视频的压缩版本”——只有动画的结果，没有动作过程。**
例如踢人一脚：只渲染 **① 踢的开始（起势蓄力）→ ② 踢的结束（命中定格）→ ③ 造成的后果（被踹飞/余波）** 这三帧结果瞬间，中间挥腿过程由观众脑补。
- **严禁**用 `camera_pan` 线性平移静态立绘假装走路/过程（`FAKE_PROCESS_SLIDE_FAIL`）；必须使用 `pose_cut` 在三态结果位置与新图之间踩拍硬切，配合挤压回弹与白闪冲击。

---

## 核心铁律（不可违背）

1. **三态结果公式 & 禁止动作复用（One Result State, One New Asset）**：
   - 每个动词动作必须拆成 `S1_start`（开始起势）、`S2_end_impact`（结束命中）、`S3_consequence`（造成后果）三张全新图片（或 1×3 结果条），严禁复用静态立绘，也不画无意义的中间过程帧。
2. **道具物理接触判定（Contacted vs. Detached）**：手握道具、手持物品等**直接接触道具画在角色图内**；脱离角色飞出、砸落、堆积的物体（如四散碎块）拆成独立透明 RGBA 图层。
3. **全中文生图提示词（Chinese-Only Prompts）**：所有生图提示词强制纯中文，锁定日系赛璐璐平涂、4-6px 深色粗描边、亚洲二次元比例，**禁用纯 `#000`/`#FFF`**（改用 `#1A1A1A`/`#F6F1E7`）。
4. **背景先出 + 四路线 2D 空间测绘 + 路径/交互点**：自选 `gemini_polygon` / `gemini_sam` / `grounded_sam` / `depth_pointcloud` 生成 `scene_anchors.json`，标定 `walkable_polygon`、障碍物、`perspective_scale_curve`、`paths`（终点如正对终点大门）与 `interaction_sockets`（如台座投放点、堆叠物遮挡层）。
5. **5 轮串行无记忆剧本迭代 + Pass5→Pass2 多模态回流 + 跨层不越界**：
   - 严格串行：`Pass 1 骨架` → `Pass 2 三态因果 CoT` → `Pass 3 三态拆层与中文提示词` → `Pass 4 pose_cut 冲击与余波` → `Pass 5 合理性与后果完整性终审`。
   - Pass 5 发现问题丢回 Pass 2（调用多模态看图注解后重走链路，上限 3 轮）。任何一层**禁止越界修改非本层问题**，加注 `[Pass X 标注：非本层问题，请 Pass (X+1) 解决]` 向下传递。
6. **强制子代理并发 + 脱敏盲审（防跳过看图）**：
   - Layer 1、Layer 3、Layer 4.1 必须按 `references/subagent-dispatch-protocol.md` 并发拉起独立 Worker。
   - 生图后必须并发拉起**脱敏盲审子代理（`Worker-Blind-Auditor`）**——绝不传原提示词，由 `scripts/vision_audit.py` 自动对账。
7. **三道人工审核门禁（`STOP-AND-WAIT`）+ 10 秒测试段先行**：
   - 门禁 ①（世界观与 A/B/C 方案）、门禁 ②（`script_v5_final.json` 与纯中文生图总表）、门禁 ③（背景 2D 测绘与路径预览图）。
   - 全片并发前先取副歌首句 **10 秒测试段** 跑通 `20 条 QA`，通过后再推全片。

---

## 五层并发工作流架构

### Layer 1：输入层 —— 先串行分轨，再三路并行提特征
1. **（串行前置）Demucs 四轨分离**：`drums` / `bass` / `vocals` / `other`。
2. **（强制并行 ×3）**：`drums` 分频 Onset、`bass` RMS、以及 `vocals` 纯 CPU 强制对齐（`scripts/vocal_align_cpu.py`）+ Gemini 多模态纠偏（含 `-30ms~-50ms` 提前量、`L1/L2/L3` 冲击标签与 `1–3` 字花字切片）。

### Layer 2：规划层 —— 5 轮串行无记忆子代理迭代
1. **世界观锁定（`world_continuity.json`）** → **【STOP-AND-WAIT 人工审核门禁 ①】**
2. **5 轮串行无记忆迭代**（`references/passes/SKILL_P1_Skeleton.md` ~ `SKILL_P5_PlausibilityQA.md`），不通过触发 `REJECT_TO_PASS2` 回流。
3. **【STOP-AND-WAIT 人工审核门禁 ②】**：审定 `script_v5_final.json` 与纯中文 `image_manifest.json`。
4. **骨架生成器**：`scripts/skeleton_and_gatekeeper.py generate` 焊死槽位与断言。

### Layer 3：实现层 —— 背景 2D 测绘 → 10 秒试点 → 全片并发生产
1. **（并发 ×S）背景先出 + 四路线 2D 空间测绘**（`scripts/map_scene_anchors.py`）→ **【STOP-AND-WAIT 人工审核门禁 ③】**。
2. **（10 秒试点门禁）** → 副歌首句 10 秒跑通盲审、归一化、门禁、渲染与 20 条 QA。
3. **（强制并发 ×M）全片生图**（`Worker-Asset-Gen`）→ **（强制并发 ×M）脱敏盲审**（`Worker-Blind-Auditor` + `vision_audit.py`）→ **（并发 ×K）抠像归一化**（`normalize_sprites.py`）。
4. **（强制并发 ×N）2D/防假滑门禁 + `pose_cut` 渲染**（`skeleton_and_gatekeeper.py gate` → `render_shot.py`）。

### Layer 4 & 5：检查层与输出层
- **Layer 4.1（强制并发 ×N）**：`render_trace.json` 数学断言 + `Worker-Shot-Critic` 审阅 `audit_filmstrip.png`（上限 3 轮）。
- **Layer 4.2（串行）**：切镜边界 `±1.5s` 核查 + `ebur128` 响度审计（`-14 LUFS`, True Peak `<= -1 dBTP`, 人声出现时音乐 Ducking `2–3 dB`）。
- **Layer 5（串行压底）**：`scripts/assemble_mv.py` 执行 `-c copy` 无损拼接 → 合入原曲 → **最后一步烧录字幕** → `yuv420p / bt709` 交付。
