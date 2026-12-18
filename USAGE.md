# ExpMVPro v3.0 使用说明

本页面向"要把 ExpMVPro 真正跑起来"的人：如何安装、按什么顺序执行、每个脚本怎么调用、哪几步必须停下来等人工审核，以及常见报错怎么处理。

> 首次了解项目请先看 [README.md](README.md)；技能执行规则以 [SKILL.md](SKILL.md) 为准。

---

## 1. 环境准备

| 项目 | 要求 | 用途 |
| :--- | :--- | :--- |
| Python | 3.10 及以上 | 运行 `scripts/` 下所有脚本 |
| `opencv-python`、`numpy` | 较新稳定版 | 测绘、抠像归一化、合成渲染、门禁校验 |
| FFmpeg | 已在 PATH 中可用 | `render_shot.py` 管道编码、`assemble_mv.py` 拼接与响度检测 |
| `whisperx`（可选） | 建议 CPU 模式 `small` + `int8` | `vocal_align_cpu.py` 的本地人声对齐；未安装时会生成占位时间轴 |
| Demucs（可选） | 任意可用版本 | 把原曲分离成 `drums / bass / vocals / other` 四轨 |
| 多模态模型 / 图像生成模型 | 由宿主 Agent 提供 | 五轮 Pass 剧本、生图、盲审、2D 测绘与纠偏 |

安装最小依赖：

```bash
pip install opencv-python numpy
# 可选：纯 CPU 人声对齐
pip install whisperx
```

确认 FFmpeg 可用：

```bash
ffmpeg -version
ffprobe -version
```

---

## 2. 安装 Skill

把仓库放到你的 Agent 技能目录，并保留 `SKILL.md`、`references/`、`scripts/` 三者相对位置不变：

```bash
git clone https://github.com/silicon-zero/ExpMVPro.git expmvpro-v3
```

在对话中触发技能：

> 用 ExpMVPro 给《歌曲名》做一支压缩结果风格的 2D 角色动画 MV，角色设定是……

宿主环境支持子代理时，主控会按 `references/subagent-dispatch-protocol.md` 并发派发 Worker；只有单核环境才降级为 `ProcessPoolExecutor` 并发。

---

## 3. 准备输入

开始之前把原始材料放进一个工作目录（下文用 `<work>` 表示）：

```text
<work>/
├── song.wav              # 原始整首歌
└── lyrics.txt            # 人工校对后的纯文本歌词，一行一句
```

四轨分离产物（`vocals.wav` / `drums.wav` / `bass.wav` / `other.wav`）按 Demucs 默认规则输出在 `<work>/stems/htdemucs/song/` 下，下文命令中的路径按你的实际位置替换。

角色设定图、世界观、曲风说明等作为提示词上下文交给 Agent；第一道门禁前 Agent 会产出可选的 A/B/C 三个方案供你选。

---

## 4. 五层流程与命令

### Layer 1 输入层：分轨与三路并行提特征

1. 用 Demucs 分离四轨（串行前置）：

   ```bash
   # 输出 vocals / drums / bass / other 四轨，默认落在 <work>/stems/htdemucs/song/ 下
   demucs -n htdemucs <work>/song.wav -o <work>/stems
   ```

2. 纯 CPU 人声对齐（与 `drums` 分频 Onset、`bass` RMS 并行）：

   ```bash
   python scripts/vocal_align_cpu.py \
     --vocals <work>/vocals.wav \
     --lyrics <work>/lyrics.txt \
     --out <work>/lyrics_aligned.json \
     --lead-ms 40
   ```

   输出 `lyrics_aligned.json`（初稿时间轴 + `-30ms ~ -50ms` 视觉提前量）和同名的 `.gemini_audit_prompt.txt` 纠偏提示包。把该提示包交给多模态模型，修正拖长音、伴唱抢词与副歌漂移，并标注 L1 / L2 / L3 冲击等级和每屏 1–3 字的花字切片。

### Layer 2 规划层：世界观 → 五轮 Pass → 骨架

1. Agent 锁定世界观，产出 `world_continuity.json`（结构见 `references/world-continuity-schema.json`）。
2. **⛔ 人工审核门禁 ①（STOP-AND-WAIT）**：确认世界观与 A/B/C 方案。
3. 五个子技能严格串行执行，每轮只输入上一轮的产物，不携带更早记忆：

   | 顺序 | 文件 | 产出 |
   | :--- | :--- | :--- |
   | Pass 1 | `references/passes/SKILL_P1_Skeleton.md` | `script_v1_skeleton.json` 粗骨架 |
   | Pass 2 | `references/passes/SKILL_P2_CausalCoT.md` | 三态因果 CoT 补全，承担回流修正 |
   | Pass 3 | `references/passes/SKILL_P3_ActionSplit.md` | 三态拆层 + 纯中文生图提示词 `image_manifest.json` |
   | Pass 4 | `references/passes/SKILL_P4_KineticFlow.md` | `pose_cut` 硬切冲击与余波编排 |
   | Pass 5 | `references/passes/SKILL_P5_PlausibilityQA.md` | 终审；不通过则 `REJECT_TO_PASS2`，最多回流 3 轮 |

4. **⛔ 人工审核门禁 ②（STOP-AND-WAIT）**：审定 `script_v5_final.json` 与纯中文 `image_manifest.json`。
5. 生成锁定槽位与强制断言的镜头骨架：

   ```bash
   python scripts/skeleton_and_gatekeeper.py generate \
     --shot-id shot_01 \
     --scene-anchor <work>/scene_01/scene_anchors.json \
     --manifest <work>/image_manifest.json \
     --duration 3.0 \
     --out <work>/shot_01.skeleton.json
   ```

   可选参数：`--duration` 默认 `3.0` 秒；`--out` 为骨架文件输出路径。

### Layer 3 实现层：背景测绘 → 10 秒试点 → 全片并发

#### 3.1 背景先出 + 四路线 2D 空间测绘

先为每个场景生成背景底图，再选一条路线生成 `scene_anchors.json` 与预览图：

```bash
# 路线 1：gemini_polygon（零本地模型依赖，输入 Gemini 输出的归一化 [0..1000] 多边形 JSON）
python scripts/map_scene_anchors.py \
  --route gemini_polygon --scene-id scene_01 \
  --image <work>/scene_01/bg.png \
  --gemini-json <work>/scene_01/gemini_polygon.json \
  --out-json <work>/scene_01/scene_anchors.json \
  --out-preview <work>/scene_01/anchors_preview.png

# 路线 2/3：gemini_sam 或 grounded_sam（需要地面掩码，障碍物掩码可选）
python scripts/map_scene_anchors.py \
  --route gemini_sam --scene-id scene_01 \
  --image <work>/scene_01/bg.png \
  --floor-mask <work>/scene_01/floor_mask.png \
  --obstacle-mask <work>/scene_01/obstacle_mask.png \
  --out-json <work>/scene_01/scene_anchors.json \
  --out-preview <work>/scene_01/anchors_preview.png

# 路线 4：depth_pointcloud（单目深度图 .npy 或 PNG；视差图加 --invert-depth）
python scripts/map_scene_anchors.py \
  --route depth_pointcloud --scene-id scene_01 \
  --image <work>/scene_01/bg.png \
  --depth-map <work>/scene_01/depth.png \
  --out-json <work>/scene_01/scene_anchors.json \
  --out-preview <work>/scene_01/anchors_preview.png
```

产物：`scene_anchors.json`（可行走多边形、障碍物、透视缩放曲线、`paths`、`interaction_sockets`）与 `anchors_preview.png`。

**⛔ 人工审核门禁 ③（STOP-AND-WAIT）**：查看预览图，确认可行走区域、障碍物与路径终点（如正对终点大门、台座投放点）无误。

#### 3.2 10 秒测试段先行

取副歌第一句（约 10 秒、2–4 个典型镜头），完整跑通：生图 → 盲审 → 抠像归一化 → 门禁 → 渲染 → 20 条 QA。**测试段不通过，不得启动全片并发。**

#### 3.3 全片生图 → 脱敏盲审 → 抠像归一化

1. 按 `image_manifest.json` 并发调用 `Worker-Asset-Gen` 生成三态结果图（`S1_start` / `S2_end_impact` / `S3_consequence`），提示词纯中文，严禁复用静态立绘。
2. 每张图并发派发 `Worker-Blind-Auditor`：**只给图片和资产类别，绝不传原提示词**。标准派发模板见 `references/subagent-dispatch-protocol.md` 第三节。每个 Worker 产出 `<asset_stem>_vision_audit.json`。
3. 对账：

   ```bash
   python scripts/vision_audit.py reconcile \
     --manifest <work>/image_manifest.json \
     --audit-dir <work>/audits
   ```

   任一资产 `FAIL` 时脚本以非零状态码退出；只重跑 `FAIL` 的资产及其盲审，通过的资产不动。

4. 抠像、去色溢与锚点归一化：

   ```bash
   python scripts/normalize_sprites.py <work>/raw/asset_01.png <work>/sprites \
     --state grounded --bg-mode auto
   ```

   `--state`：`grounded`（脚底锁统一基线）/ `seated`（保留坐姿重心偏移）/ `airborne`（保留腾空高度）。`--bg-mode`：`auto` / `white` / `green` / `rgba`。

#### 3.4 门禁校验与分镜渲染

```bash
# 渲染前门禁：检查空槽位、微幅假动、假平移、缺少结果态、踩出可行走区、撞障碍、偏离透视曲线、缺少盲审 PASS 等
python scripts/skeleton_and_gatekeeper.py gate \
  --shot <work>/shot_01.json \
  --scene-anchor <work>/scene_01/scene_anchors.json \
  --audit-dir <work>/audits

# 确定性合成：输出 shot.mp4、render_trace.json、audit_filmstrip.png
python scripts/render_shot.py <work>/shot_01.json <work>/edit/shots/shot_01 --base-dir <work>
```

`gate` 的 `--skip-vision-audit` 仅用于本地无图干跑调试，正式生产禁止使用。

### Layer 4 & 5 检查与输出

- **Layer 4.1**：并发派发 `Worker-Shot-Critic` 审阅每个镜头的 `audit_filmstrip.png` 与 `render_trace.json`，上限 3 轮。
- **Layer 4.2**：串行核查切镜边界 `±1.5s` 与 `ebur128` 响度（`-14 LUFS` 左右，True Peak `≤ -1 dBTP`，人声出现时音乐 Ducking `2–3 dB`）。
- **Layer 5**：无损拼接并最后烧录字幕：

  ```bash
  python scripts/assemble_mv.py \
    --shots <work>/edit/shots/shot_01/shot.mp4 <work>/edit/shots/shot_02/shot.mp4 \
    --audio <work>/song.wav \
    --out <work>/final_mv.mp4 \
    --subtitles <work>/subs.ass
  ```

  `--shots` 按成片顺序列出，`--subtitles` 可省略（支持 ASS/SRT），交付规格为 `yuv420p / bt709`。

---

## 5. 脚本速查表

| 脚本 | 子命令 | 关键参数 | 主要产物 |
| :--- | :--- | :--- | :--- |
| `vocal_align_cpu.py` | — | `--vocals` `--lyrics` `--out` `--lead-ms`(默认 40) | `lyrics_aligned.json` + `.gemini_audit_prompt.txt` |
| `map_scene_anchors.py` | — | `--route` `--scene-id` `--image` `--out-json` `--out-preview`，按路线追加 `--gemini-json` / `--floor-mask` `--obstacle-mask` / `--depth-map` `--invert-depth` | `scene_anchors.json` + `anchors_preview.png` |
| `skeleton_and_gatekeeper.py` | `generate` | `--shot-id` `--scene-anchor` `--manifest` `--duration` `--out` | `*.skeleton.json` |
| `skeleton_and_gatekeeper.py` | `gate` | `--shot` `--scene-anchor` `[--audit-dir]` `[--skip-vision-audit]` | PASS 退出 0；失败打印 *errs* 并退出 2 |
| `vision_audit.py` | `reconcile` | `--manifest` `[--audit-dir]` | 写回 `reconcile_status`；FAIL 退出 2 |
| `normalize_sprites.py` | — | 位置参数 `input output_dir`；`--state` `--bg-mode` | 归一化后的 RGBA 精灵与锚点信息 |
| `render_shot.py` | — | 位置参数 `shot_json out_dir`；`--base-dir` | `shot.mp4`、`render_trace.json`、`audit_filmstrip.png` |
| `assemble_mv.py` | — | `--shots ...` `--audio` `--out` `[--subtitles]` | 成片 MP4（含响度检查） |

---

## 6. 门禁与红线

### 三道人工门禁（STOP-AND-WAIT）

| 门禁 | 时机 | 需要你确认的内容 |
| :--- | :--- | :--- |
| ① | 世界观锁定后、五轮 Pass 之前 | 世界观 + A/B/C 方案 |
| ② | 五轮 Pass 完成后、生图之前 | `script_v5_final.json` + 纯中文 `image_manifest.json` |
| ③ | 背景测绘后、10 秒试点之前 | `scene_anchors.json` 与 `anchors_preview.png` |

### 门禁会拦截的典型错误码

- `FAKE_PROCESS_SLIDE_FAIL`：角色图层上 `> 0.35s` 的 `camera_pan` 假平移。
- `MISSING_RESULT_STATES_FAIL`：长于 `1.2s` 的动作镜缺少 `≥ 2` 张结果帧或没有 `pose_cut` / `sprite_swap` 切换。

### 盲审与 20 条 QA

- 盲审 Worker 的上下文里**不得出现原提示词、台词或预期动作**，只传图片与资产类别；对账完全由 `vision_audit.py` 在 Python 中完成。
- 生图提示词必须全中文；图像禁用纯 `#000` / `#FFF`，改用 `#1A1A1A` 与 `#F6F1E7`。
- 完整 12 条反 PPT 味硬参数、L1/L2/L3 冲击预算、反 AI 味自检 7 问与 QA 20 条见 `references/aesthetic-restraint-and-qa.md`。

---

## 7. 常见问题

**Q：`vocal_align_cpu.py` 提示 whisperx 未安装？**
A：脚本仍会生成占位时间轴和 Gemini 纠偏提示包。装上 `whisperx` 后重跑即可得到真实对齐初稿；最终一律以多模态纠偏后的时间轴为准。

**Q：`gate` 返回失败但不知道该改哪里？**
A：脚本会把每条错误打印到 stderr 并以状态码 2 退出。按错误类型修：假平移改 `pose_cut`；缺结果态补 `S1/S2/S3` 新图；越界/穿模按 `scene_anchors.json` 的 `walkable_polygon`、障碍物和透视曲线修正落点；缺盲审先补跑 `Worker-Blind-Auditor` 并 `vision_audit.py reconcile`。

**Q：`vision_audit.py reconcile` 一直 FAIL？**
A：检查 `*_vision_audit.json` 是否放在 `--audit-dir` 下且文件名与资产一一对应；再核对 `detected_frame_count`（如 1×3 精灵条必须正好 3 格）、角色是否漏画接触道具、背景是否误出人物。只重跑 FAIL 的资产。

**Q：能跳过 10 秒测试段直接全片生产吗？**
A：不能。这是硬性门禁，用来在低成本阶段暴露节奏、构图和测绘问题。

**Q：没有多子代理的宿主环境怎么办？**
A：按协议允许的"单核降级例外"处理：本地 Python 耗时任务用 `concurrent.futures.ProcessPoolExecutor` 并发，盲审步骤仍须独立执行、不得用原提示词自审。