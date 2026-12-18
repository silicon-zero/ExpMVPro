# ExpMVPro v2.2 多智能体并发派发协议与盲审隔离规范

针对此前 Agent 在执行 SKILL 时**“无视并行标记、单线程顺序硬撸、生图后不看图直接脑补通过”**的问题，本协议将并行调度与盲审隔离固化为硬性执行规范。

---

## 一、 强制并发调度铁律（Orchestrator Rules）

1. **严禁单线程循环替代并发**：只要宿主平台支持拉起子代理（Sub-Agent / Task / Worker）或并发工具调用，主控 Agent **绝对禁止**在主上下文里串行逐个处理：
   - Layer 1 的 3 路音频特征提取（`drums` / `bass` / `vocals`）
   - Layer 3.1 的多场景背景生成与 2D 测绘
   - Layer 3.2 的多动作角色新图生成
   - Layer 3.2b 的 **盲审视觉质检（Blind Vision Audit）**
   - Layer 3.3 的 `normalize_sprites.py` 清洗
   - Layer 3.4 的 `gate` + `render_shot.py` 原子镜头渲染
   - Layer 4.1 的单镜双轨 QA 核查
2. **上下文隔离与单槽位原则**：每个子代理只接收**自己负责的那一个 `scene_id` / `asset_id` / `shot_id` 的最小必要输入**，严禁把整首歌的全部分镜塞给单个子代理。
3. **单核降级例外**：仅当宿主环境完全不具备拉起子代理能力时，主控方可降级，且对本地 Python 耗时任务（测绘、清洗、渲染）必须使用 `concurrent.futures.ProcessPoolExecutor` 并发执行。

---

## 二、 五类标准子代理角色与派发契约

| 子代理角色 | 所属层级 | 并发粒度 | 隔离输入 | 强制落盘输出 |
| :--- | :--- | :--- | :--- | :--- |
| `Worker-Audio-Feature` | Layer 1 | ×3 并行 | 对应分离音轨 (`drums.wav` / `bass.wav` / `vocals.wav`) | `audio_drums.json` / `audio_bass.json` / `lyrics_aligned.json` |
| `Worker-Asset-Gen` | Layer 3.1/3.2 | 按场景/资产并行 | `image_manifest.json` 中单条中文提示词 + 参考设定图 | 原始 PNG 图片 |
| **`Worker-Blind-Auditor`** | **Layer 3.2b** | **按每张生成图并行** | **仅传图片文件 + 资产类别（绝不传原提示词！）** | **`<asset_stem>_vision_audit.json`** |
| `Worker-Shot-Renderer` | Layer 3.4 | 按 `shot_id` 并行 | `shot_XX.skeleton.json` + 对应 `scene_anchors.json` + 过审资产路径 | `shot_XX.json` + `/edit/shots/shot_XX/shot.mp4` + `render_trace.json` + `audit_filmstrip.png` |
| `Worker-Shot-Critic` | Layer 4.1 | 按 `shot_id` 并行 | `audit_filmstrip.png` + `render_trace.json` | `critic_XX.json` (`PASS` / `FAIL` + 坐标修正建议) |

---

## 三、 盲审视觉质检子代理（`Worker-Blind-Auditor`）标准派发提示词

派发 `Worker-Blind-Auditor` 时，**严禁在上下文中出现原中文生图提示词、分镜台词或预期动作描述**，必须使用以下脱敏模板：

### 模板 A：角色动作图 / 精灵条盲审
```text
你是一个完全独立、没有任何上下文背景的视觉质检员。请仔细查看附带的这张图片，仅根据你眼睛实际看到的画面内容，严格按以下 JSON 格式输出客观事实，不要猜测也不要脑补：
{
  "asset_category": "character",
  "detected_frame_count": <整数：图中包含几个独立的角色动作格/人物实体>,
  "pose_category": "<grounded_standing | grounded_crouch | seated | airborne | closeup | other>",
  "facing": "<left | right | front | back>",
  "held_props": ["<列出角色手里实际握着或接触的道具名称，没有则填 []>"],
  "has_watermark_or_garbled_text": <true | false>,
  "has_severe_cropping": <true | false：是否出现缺手缺脚/头顶被切>,
  "background_type": "<transparent | solid_white | solid_green | complex_scene>",
  "notes": "<用一句话客观描述你看到的动作与异常>"
}
```

### 模板 B：背景底图盲审
```text
你是一个完全独立、没有任何上下文背景的场景质检员。请仔细查看附带的这张背景图片，仅根据画面实际内容输出以下 JSON，禁止脑补：
{
  "asset_category": "background",
  "has_character": <true | false：画面中是否误出现了任何人物或角色剪影>,
  "perspective_type": "<eye_level | slight_high_angle | steep_top_down | fisheye_distorted>",
  "has_flat_walkable_ground": <true | false：画面底部是否有平坦可站立的地面>,
  "has_horizontal_seat_or_desk": <true | false：若有桌椅，桌面/椅面是否水平可坐>,
  "has_watermark_or_garbled_text": <true | false>,
  "notes": "<用一句话客观描述场景透视与可用地面/座位情况>"
}
```

---

## 四、 盲审对账与返工闭环

1. 所有 `Worker-Blind-Auditor` 落盘 `*_vision_audit.json` 后，主控统一调用：
   `python3 scripts/vision_audit.py reconcile --manifest image_manifest.json`
2. 脚本自动将视觉客观事实与 `image_manifest.json` 预期字段比对：
   - 只要出现 `detected_frame_count` 不符（如 1×3 精灵条画成 2 帧或 4 帧）、背景误出人物、角色手里漏画接触道具、或 `pose_category` 严重不符，脚本将该资产标记为 `FAIL` 并以非零状态码退出。
   - **主控仅针对 `FAIL` 的资产重新并发派发 `Worker-Asset-Gen` + `Worker-Blind-Auditor`**，已通过的资产保持不动。
3. 门禁编译器 `scripts/skeleton_and_gatekeeper.py gate` 会强制校验每张引用的资产是否都具备 `"reconcile_status": "PASS"` 的审计单，彻底堵死“不看图直接合成”的漏洞。
