# ExpMVPro v3.0

**压缩结果叙事（Result-Only Compression）的 2D 角色动画 MV 制作 Skill。**

一句话概括它的核心思想：**用图片做出一个"视频的压缩版本"——只画动画的结果，不画动作过程。**

比如踢人一脚，只渲染三帧结果瞬间：

```
① S1_start 起势蓄力  →  ② S2_end_impact 命中定格  →  ③ S3_consequence 被踹飞 / 余波
```

中间的挥腿过程交给观众的大脑自动脑补。ExpMVPro 把这一套方法固化成了可被 Agent 直接执行的五层并行工作流、5 个串行无记忆 Pass 剧本、7 个确定性 Python 脚本和 20 条验收 QA。

---

## 它解决什么问题

| 常见翻车 | ExpMVPro 的做法 |
| :--- | :--- |
| 用静态立绘 `camera_pan` 平移假装走路 | `pose_cut` 在重拍瞬间硬切结果帧，配合挤压回弹与白闪冲击；门禁直接拦截 `FAKE_PROCESS_SLIDE_FAIL` |
| 动作只画起手、不画后果 | 三态结果公式强制 `S1 → S2 → S3` 拆层，门禁校验 `MISSING_RESULT_STATES_FAIL` |
| 生图后不看图、"脑补通过" | 脱敏盲审子代理 `Worker-Blind-Auditor` 只看图出 JSON，再由 `vision_audit.py` 确定性对账 |
| 每句都炸、满屏转场、字幕压脸 | L1/L2/L3 三级冲击预算 + 反 PPT 味 12 条硬参数 + 20 条 QA |
| 角色走出可行走区域、穿模、比例漂移 | 四路线 2D 空间测绘生成 `scene_anchors.json`，标定可行走多边形、障碍物、透视缩放曲线、路径与交互点 |
| 一上来全片生成、返工成本爆炸 | 三道 `STOP-AND-WAIT` 人工门禁 + 副歌首句 10 秒测试段先行 |

---

## 核心特性

- **五层并行工作流**：输入层（Demucs 四轨分离 + 三路并行提特征）→ 规划层（5 轮串行无记忆剧本迭代）→ 实现层（背景测绘 → 10 秒试点 → 全片并发）→ 检查层（数学断言 + 审片）→ 输出层（无损拼接 + 烧字幕）。
- **5 轮无记忆 Pass**：`P1 骨架` → `P2 三态因果 CoT` → `P3 三态拆层与中文提示词` → `P4 结果硬切编排` → `P5 合理性与后果完整性终审`，发现问题从 Pass 5 回流 Pass 2，最多 3 轮。
- **纯中文生图提示词**：锁定日系赛璐璐平涂、4–6px 深色粗描边，禁用纯 `#000` / `#FFF`。
- **接触道具规则**：握在手里、直接接触的道具画进角色图；脱离飞出、砸落堆积的物体拆成独立透明 RGBA 图层。
- **四路线 2D 空间测绘**：`gemini_polygon` / `gemini_sam` / `grounded_sam` / `depth_pointcloud`。
- **确定性渲染**：`render_shot.py` 严格按声明式 `shot.json` 执行固定运动原语，输出 `render_trace.json` 和 `audit_filmstrip.png`。
- **纯 CPU 中文人声对齐**：`vocal_align_cpu.py` 生成初稿时间轴 + Gemini 多模态纠偏提示包，注入 `-30ms ~ -50ms` 视觉提前量。

---

## 仓库结构

```text
ExpMVPro/
├── SKILL.md                        # 技能主入口：核心铁律 + 五层工作流
├── README.md                       # 欢迎页（本文件）
├── USAGE.md                        # 使用说明：安装、流程、脚本命令、门禁与 QA
├── CONTEXT_BUNDLE.md               # v3.0 范式纠偏与历代演进上下文打包
├── references/
│   ├── passes/                     # 5 个串行 Pass 子技能 P1 ~ P5
│   ├── subagent-dispatch-protocol.md   # 并发派发协议与盲审隔离规范
│   ├── aesthetic-restraint-and-qa.md   # 反 PPT 味 12 条 + 冲击预算 + QA 20 条
│   ├── motion-kinetics-recipes.md      # 三帧结果硬切配方
│   └── *-schema.json               # 剧本 / 资产 / 镜头 / 场景锚点数据结构
└── scripts/
    ├── vocal_align_cpu.py          # 纯 CPU 中文人声对齐
    ├── map_scene_anchors.py        # 四路线 2D 空间测绘
    ├── skeleton_and_gatekeeper.py  # 骨架生成器 + 门禁编译器
    ├── vision_audit.py             # 盲审视觉质检对账器
    ├── normalize_sprites.py        # 抠像、去色溢与锚点归一化
    ├── render_shot.py              # 确定性分镜合成引擎
    └── assemble_mv.py              # 无损拼接 + 合入原曲 + 最后烧字幕
```

---

## 快速开始

1. 克隆仓库到你的 Agent 技能目录：

   ```bash
   git clone https://github.com/silicon-zero/ExpMVPro.git expmvpro-v3
   ```

2. 安装 Python 依赖与 FFmpeg（详见 [USAGE.md](USAGE.md)）。
3. 把 `expmvpro-v3` 文件夹放进你的技能目录，下一轮对话直接说：

   > 用 ExpMVPro 给这首歌做一支压缩结果风格的 2D 角色动画 MV

4. 按流程通过三道人工审核门禁（世界观与方案 → 定稿剧本与生图总表 → 背景测绘预览），再放行全片。

完整步骤、每个脚本的命令行参数、门禁不通过时的排查方法都在 **[USAGE.md](USAGE.md)**。

---

## 适用场景

- 二次元 / 日系平涂风格的角色动画 MV、歌曲 PV
- 希望用图像生成 + 确定性合成引擎完成"高信息密度、强卡点、无中间帧"的短片
- 有 Agent 编排能力的宿主环境（支持拉起子代理并发）；单核环境也可降级运行

## 进一步了解

- 为什么这样设计：先读 [CONTEXT_BUNDLE.md](CONTEXT_BUNDLE.md)
- 技能执行规则：读 [SKILL.md](SKILL.md)
- 上手操作：读 [USAGE.md](USAGE.md)