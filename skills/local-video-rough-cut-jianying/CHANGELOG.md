# CHANGELOG

> 版本号写在 `VERSION`（一行，形如 `2026.11.18`）。换机器部署后先比对 `VERSION`，
> 再决定是「整目录替换」还是「只打增量」。增量文件清单见每节末尾。

---

## 2026.12.03（二）—— 模式 D：一镜到底口播自剪（无台本）

### 背景

用户给了一条 49s 一镜到底的口播素材、一份台本，但真正的诉求是：「**没有台本也能剪**——你自己识别气口、
摄影师的指令、咳嗽、卡壳、嗯啊、停顿、口水音，把它们剪掉」。这四类东西都不是"台本没写"，而是**声音本身有毛病**，
所以判据不该来自台本，而该来自音频。前两版还各翻过一次车：咳嗽混在「活动只有三天」前面（切点太宽）、
以及"词把咳嗽覆盖了"导致规则永远抓不到。

### 新增：模式 D + 三个脚本

| 脚本 | 作用 | 环境 |
|---|---|---|
| `autocut_talking_head.py` | 事件识别 → `plan.json` + `autocut.json` | asrenv |
| `build_talking_head_draft.py` | plan → 两轨草稿（视频 1 + 字幕 1）+ 字幕型升级 | jyenv |
| `qc_talking_head.py` | 2 轨结构 / 段首尾相接 / 字幕 §9 / 语速（下一条紧接降级为警告） | jyenv |

判定链（详见 `references/talking-head-autocut.md`）：自适应阈值（P10 底噪 + 0.55×动态范围）→
**词地址清洗**（词内 ≥0.25s 静音就拆词、文字只留最后一截）→ 孤立短块 / 句尾边角 → 停顿只留最安静的 0.32s 换气 →
语气词双证据 → 卡壳 → 严格口令表。每条事件都带 `type/src/action/reason/confidence`，写进 `autocut.json`。

### 实测（示例城市活动 49.47s 素材，无台本、全自动）

- 自动只留最后一遍（0–26.26s 是更早的整遍）→ 再删 1 处清嗓、5 处非词汇发声、1 处长停顿 → **20.07s / 5 段 / 10 条字幕**
- 命中人工版（20.6s，同一素材手工切）里那两个"咳嗽"：36.29–36.53 的清嗓、41.72–42.02 的 30ms 噪音尾巴
- 5 段单独回读转写：首尾字都在，没有切字
- 自动字幕有 ASR 误识（许多/千云港/团卷/大豆杯）→ 已在 D4 写死「专有名词必须提示人工过一遍」

### 实测踩坑（都写进脚本注释与 reference）

| 坑 | 现象 | 根因/处理 |
|---|---|---|
| 咳嗽被词"覆盖" | 清嗓 0.24s 被抓成 0.88s 的「线」，按"不被词覆盖"永远漏检 | 词内有 ≥0.25s 静音就拆词、文字只留最后一截（S1） |
| 保护带按词尾算 ⇒ 咳嗽复活 | 篓的词尾比真实发音晚 0.1s，保护带把咳嗽整段放回来 | 保护带按**能量块**算：切口离语音块 0.10s（尾）/0.06s（头） |
| 切太紧 ⇒ 尾音被切 | 「篓」字后 0.03s 下刀，回读变成「张一龙」 | 同上；回读验证时要用**同一段源片**做对照，别把短片段本身的 ASR 噪声当成切坏 |

### 同步改动

- SKILL.md 模式表加第 5 列；新增「模式 D：一镜到底口播自剪（无台本）」整节（D1 命令 / D2 判据 / D3 硬边界 / D4 QC / D5 交付字段）
- 输入前提与第 1 步：**台本不再是硬前提**，只剩"没有台本且不满足模式 D"才中止
- 工具表加模式 D 三个脚本 + 两个必踩点（ASR 把咳嗽并进词、切点必须回读验证）

### 增量文件

`SKILL.md`、`references/talking-head-autocut.md`、`scripts/autocut_talking_head.py`、
`scripts/build_talking_head_draft.py`、`scripts/qc_talking_head.py`、`CHANGELOG.md`

---

## 2026.12.03 —— 同一素材的重复口播：永远用最后一遍

### 背景

一条 49.47s 素材里，同一段台本被完整念了两遍：1.52–24.26s（一口气念完、手里没拿产品）、
25.92–49.04s（语速稳、手举洗衣液）。第一版粗剪「选更稳的一遍」选对了，但依据是临场判断：
换个 agent、换一天，完全可能选第 1 遍，或者从两遍里各借几句混拼。用户要求把这条固化成规则。

### 规则（写进 SKILL.md「工作边界」新小节）

- 同一源文件里同一段台本被完整念了多遍 → **永远取最后一遍**，前面各遍整体不进时间轴。
- **不许挑句子混拼**（跨遍借句），也**不许几遍连起来**拼成「同一段台词说两遍」。
- 「最后一遍」的边界按语音实测定：ASR 逐词时间码 + **10ms RMS 能量包络**核对（长停顿后 ASR 常把字头标早
  0.2–0.5s，只有包络是准的），两端保护带 0.03–0.15s；遍内停顿仍走第 5 步。
- 前面各遍（含起拍、试念、清嗓）整段排除，写进 `source_coverage.json.excluded`，原因固定为
  「同一台本的更早整遍，按规则取最后一遍」；交付说明列出采用的遍次与源区间。
- **唯一例外**：最后一遍明显不完整（中断、出画、音频损坏、用户否掉）→ 回退上一整遍，交付说明写明原因。
- 同一句话的零散重录/口误重说不适用本规则，仍按气口处理。

### 同步改动

- 第 4 步（台本排序）加一句：先按本规则定遍次，再在选定那一遍内部做匹配与排序。
- `references/multi-video-script-matching.md` §4：同文件内多 take **直接定最后一遍，不必问用户**；
  跨文件独立 take 仍先报告候选。§6 增补验收案例（三遍取最后一遍、不混拼）。

### 增量文件

`SKILL.md`、`references/multi-video-script-matching.md`、`CHANGELOG.md`、`VERSION`

---

## 2026.11.20 —— 模式 C（人流 / 现场火爆卡）

### 背景：一个「没有口播、只有现场人流」的片子，前三套流程都套不上

客户给的是**五个纯现场短视频**（排队、货架、拎袋、价签、走动），要求「剪成同类热门视频那种感觉，
字幕文案我发你一张截图」。这条片子：没有口播 → A 的 ASR 无事可做；没有台本链接 → B 不成立；
没有指定音色 → B′ 不成立；而且字幕不是逐句字幕，而是**一块从头挂到尾的 5 行广告贴片**。

### 新增：模式 C（`references/crowd-event-mode.md` + 3 个脚本）

- **5 镜模板**（人气 1.5–1.8s / 货 1.3–1.6s / 人 1.6–2.0s / 价 2.0–2.4s / 走 5–7s），
  总长 12–15s；纯硬切、无变速、无推拉；前 3 镜固定机位、只有 ④ 慢摇 ⑤ 走位；
  **切点不卡鼓点**（实测参考片偏差 0.09–0.36s 也成立）。
- **5 行贴片**（`references/crowd-event-caption-preset.json`）：品牌三重描边、活动/时间/限量金黄、
  价格白→奶油渐变+黑描边；位置 7.0% / 15.2% / 21.0% / 69.8% / 77.5%（1080×1920）。
- 新脚本 `crowd_event_caption.py`（文案→透明 PNG，自带行宽/安全区校验）、
  `crowd_event_cut.py`（plan→成片+母版，`audio=source` 时逐段响度对齐 -28dB）、
  `crowd_event_draft.py`（视频 N 段 + 贴图轨的两轨草稿）、公共库 `crowd_event_lib.py`。

### 三个实测踩坑（都进了 `env-and-pitfalls.md`）

| 坑 | 现象 | 根因 |
|---|---|---|
| 坑 9 | 剪映自带的 `ffmpeg.exe` 报 `Unrecognized option 'crf'` | 那个构建没编 `libx264`，只有 `h264_mf/nvenc/qsv`；流程里必须用 `E:\auto_cut\tools\ffmpeg`（或 `imageio-ffmpeg` 自带的构建） |
| 坑 10 | 贴图 PNG 在剪映里不显示 / 轨道压不住视频 | 草稿里图片素材必须是 `type="photo"` 且 `render_index` 高于视频段；pyJianYingDraft 默认写成 `type="video"` |
| 坑 11 | 每段画面都比计划晚 0.2–0.6s | ffmpeg `trim` 用了**时间轴累计帧号**去切**单个素材**；素材内必须用 `in_s × fps` 换算 |

### 新增：模式 C 的 20 套字幕排版

同一段文案、同一张底图渲了 20 套风格（**基准款 / 顶部左对齐 / 左右竖排 / 底部堆叠 / 双色分栏 /
色块标签 / 斜切巨字 / 霓虹 / 镂空 / 多色渐变 / 电影字幕条 / 综艺爆炸 / 极简白字 / 报纸印章 /
角标卡片 / 中缝横幅 / 斜向双排 / 数字巨型 / 中英双语**），每套给出位置、字号、行距、颜色、描边与发光，
并标了适用场景。给用户挑风格时直接发 `references/crowd-event-caption-variants.md`；
要图就跑 `python scripts\crowd_event_variants.py <底图> --outdir <目录> --sheet 总览.jpg`。

踩坑：竖排不能逐字带 padding 排（会散开），要按"每字墨迹高度 + 固定 gap"累加；
斜排要绕**墨迹中心**旋转，绕图层中心转会把字甩出画布。

**同日可移植化**：SKILL.md 命令示例里的本机绝对路径全部换成占位符
（`$JY = "<jyenv python.exe>"` / `$SK = "<skill 目录>\scripts"` / `<草稿根目录>`），
本机取值留在行尾注释 + `env-and-pitfalls.md` 第 1 节；并在模式表后加了一段占位符说明。
脚本代码不读这些字面量（走 `_paths.py` 的环境变量），换机器只需设
`CUT_TOOLS` / `FFMPEG` / `CUT_PROBE` / `CUT_DRAFT_ROOT`。

**同日定版（用户红线删掉 02/07/12/14/17 后）**：20 套 → **15 套**（删掉顶部左对齐五连 / 色块标签 /
电影字幕条 / 极简白字 / 中缝横幅），重编号 01–15，并把这版**字幕规范固化成 R1–R10**写进
`crowd-event-mode.md` §2.1（正排 / 中缝留白 / 安全区 / 字数 / 字阶 / 描边 / 发光 / 行距 / 七色 / 常驻），
SKILL.md 的 C4 改为「按 R1–R10 逐条核」。新增 `validate_variants.py`（只读校验，禁止改写数据），
`apply_selection.py` 支持 `--drop/--keep` 一键筛 + 重编号 + 重出图文档。

**同日修订（用户反馈「不要歪七扭八、屏幕中间不要有字幕」）**：20 套里 9 套重做——
删掉全部旋转/斜切/竖排（03、04 竖排改成横向布局；08、13、18 去掉角度；19 的「元起」改横排），
并把压在画面中段的 4 套（08、17、19 等）全部下移。新增两条硬约束进 SKILL.md C4 与
`crowd-event-mode.md` §2：**全正排** + **中缝 33%–66% 不得有墨迹**。
`fix_variants.py` 里加了机器校验（黑底渲染 → 数中缝带里有墨迹的行数，必须为 0），当前 20/20 通过。

### 改动文件清单

新增：

```
references/crowd-event-mode.md
references/crowd-event-caption-preset.json
references/crowd-event-caption-variants.json
references/crowd-event-caption-variants.md
scripts/crowd_event_lib.py
scripts/crowd_event_caption.py
scripts/crowd_event_cut.py
scripts/crowd_event_draft.py
scripts/crowd_event_variants.py
```

修改：

```
SKILL.md                       ← description 加模式 C；模式表扩到 4 列；新增「模式 C」一节（C1–C5）；
                                  完成回复与关键边界补模式 C 条目；参考表/脚本表各加两行
references/env-and-pitfalls.md ← 新增坑 9 / 坑 10 / 坑 11
CHANGELOG.md                   ← 本节
VERSION                        ← 2026.11.20
```

未改动：`render_cut.py`、`build_remix_draft.py`、`qc_remix_draft.py`、`audio_remix_lib.py`、
`semantic_qc.py`、`subtitle_module.py`、`transcribe_audio.py`、`extract_source_audio.py`、
`index_footage.py`、`_paths.py` 及字幕规范相关文件。

---

## 2026.11.18 —— 模式 B′（AI 配音混剪）+ 画面语义闸门

上一版没有版本号（2026-10-19 装机版）。这一版是第一次带版本号发布。

### 背景：一个 36/36 全绿却错到离谱的片子

一次真实的「AI 口播 + 门店探店」粗剪里出了三类错，其中两类**现有校验完全拦不住**：

| 错 | 现象 | 为什么没被发现 |
|---|---|---|
| 空间错配 | 台本「四楼有家三千平米」，画面是**室外夜市服装摊**（有行道树和街灯） | `qc_remix_draft.py` 只校验时间/轨道/字幕样式，**对画面内容一无所知**，照样 `ok: true` 36/36 |
| 品类错配 | 台本「棉拖鞋两双九块九 / 90白鸭绒羽绒服」，画面是人群过道 | 配画对照表是女装门店场景（镜子/笑脸/导购），没有「点名商品必须出镜」的条目 |
| 读法错 | TTS 把「90白鸭绒」读成「九十白鸭绒」 | skill 只有模式 A（原生台词）和模式 B（原生配音），**没有「按台本合成配音」这条路径**，于是隐含假设「台本原文 = TTS 输入」 |

根因分析里有一条是我自己的执行错：用 270×480 的缩略图拼图判断「室内/室外」。
夜色 + 满屏亮货架的那个尺寸下，室外夜市和室内批发大厅几乎分不出来；
我据此写了错的 `picture` 描述，再拿错描述去做目检 —— 自洽通过。

### 新增：模式 B′（AI 配音混剪）

`SKILL.md` 新增一节，并把模式选择表从 2 列扩到 3 列。

- **B′1 台本 → TTS 输入必须先做「读法转换」**：`90白鸭绒→九零白鸭绒`、`95→九五`、
  `599→五百九十九`、`9.9→九块九`、`4F→四楼`、`100米→一百米`。
  **字幕仍显示数字写法**，两者差异写进 `cut_plan.voice` 与 `narration.json`。
- **B′2 音色不是用户点名的那一个时必须直说**：剪映「真人播客女 / 克隆音色」是云端音色库
  （`Resources\tts\` 只有 speaker 名单和 token，没有模型），本机只能用近似音色 + 明确声明。

### 新增：画面语义闸门（A / B / B′ 全部强制）

`SKILL.md` 新增一节 + 新脚本 `scripts/semantic_qc.py`：

```powershell
python scripts\semantic_qc.py <project_dir>\cut_plan.json make    # 逐镜抽 ≥540×960 单帧 + 模板
python scripts\semantic_qc.py <project_dir>\cut_plan.json check   # 全 ok 且无室内外冲突 → ok:true
```

- 每镜必须在 cut_plan 里标 `env`（indoor/outdoor）与 `tod`（day/night）；
- **属性判定必须看 ≥540×960 的单帧**，缩略图拼图只用来找时间码；
- `check` 把文案里的空间词/路径词与 `env` **硬对撞**：室内外互换直接 fail；
- 文案点名了商品而画面描述里没有 → warn；
- 没有对应素材必须写进 `semantic_qc.json` 的 `unmatched`，并在交付说明里点名；
- `verdict: "TODO"` 不算通过 —— 闸门的目的是**逼人真的看一眼**。

**`qc_remix_draft.py` 的 `ok` 从此不许用来支撑「画面对得上」的结论**（写进了关键边界）。

### 新增：`env-and-pitfalls.md` 坑 8

改台本重剪时复用同一个 `project_dir`，`render_cut.py` 会覆盖 `<project_dir>\clips\*.mp4`，
**上一版草稿还开着但画面已经和它的时间轴错开，且任何脚本都不报错**。
规则：台本改一次就换新 `project_dir`，旧目录只读保留。

### 新增：`setup/smoke/smoke_semantic_gate.py`

纯逻辑 smoke，不需要 ffmpeg / 剪映 / 模型，任意 python 都能跑。覆盖：
词表推断 7 例 + 正确配置通过 + `TODO` 拦截 + 室内外冲突拦截 + 修正后通过。

### 改动文件清单（打增量就取这些）

新增：

```
scripts/semantic_qc.py
setup/smoke/smoke_semantic_gate.py
VERSION
CHANGELOG.md
```

修改：

```
SKILL.md                                  ← 模式表加 B′；新增「模式 B′」「画面语义闸门」两节；
                                            B5 增加语义签核步骤；关键边界加 6 条；脚本表加 semantic_qc.py
references/audio-remix-workflow.md        ← ⑤-b 属性打标 / ⑤-c 对撞表 / ⑤-d 无素材 / ⑤-e 写进 cut_plan；
                                            ⑨ 换成闸门流程；故障对照表补 4 行
references/env-and-pitfalls.md            ← 新增坑 8（project_dir 复用）
setup/README.md                           ← 三个 smoke → 四个 smoke
```

未改动（合并不必碰）：`render_cut.py`、`build_remix_draft.py`、`qc_remix_draft.py`、
`audio_remix_lib.py`、`index_footage.py`、`transcribe_audio.py`、`subtitle_module.py`、
`extract_source_audio.py`、`_paths.py` 以及 `references\` 下的字幕规范相关文件。



