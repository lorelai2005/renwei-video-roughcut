# renwei-video-roughcut

仁维短视频 Agent · 视频粗剪

> v0.2.0 · `local-video-rough-cut-jianying` skill 已从旧工作区迁入本仓（skill 版本 2026.12.03）

## 这个仓负责什么

- 素材分组与台本匹配（多口播 / 多台本）
- 按台本排序、删气口、切点对齐字幕
- 生成可在剪映专业版继续精修的草稿（视频轨 + 字幕轨，配音混剪多一条音频轨）
- 粗剪质检：覆盖度、时长、切点是否落在句尾、画面对不对得上文案

## 不负责什么

- 脚本创作与改写 → `renwei-script-gen`
- 账号复盘与目标制定 → `renwei-account-review`
- 精剪、特效、成片交付

## 上下游

- 上游：脚本产物、素材目录（本地文件系统）
- 下游：成片进入发布流程；粗剪结果回写 `renwei-account-review` 的进度记录
- 跨仓协作只经数据契约与接口，仓与仓之间不互相 `import`。

## 功能与用法

对应《仁维业务ai操作手册》的「视频粗剪」部分。先说结论：**只有五种模式，先判模式再动手**。

| 模式 | 什么时候用 | 声音从哪来 | 轨道 |
| --- | --- | --- | --- |
| A 原生台词粗剪 | 给了素材目录 + 台本，要按台本顺序拼 | 素材自己的口播 | 视频 1 + 字幕 1 |
| B 原生配音混剪 | 台本里有原视频链接，要用原视频配音当声音 | 从链接提取的原视频配音 | 视频 1 + **音频 1** + 字幕 1 |
| B′ AI 配音混剪 | 点名音色 / 要用 AI 口播念台本 | 按台本 TTS 合成 | 视频 1 + 音频 1 + 字幕 1 |
| C 人流现场火爆卡 | 没有口播，只有现场素材 + 1–5 行字幕文案 | 默认静音（原声留轨） | 视频 1 + 图片贴图 1 |
| D 一镜到底自剪 | 一条口播素材、没有台本，只删气口/卡壳 | 素材自己的口播（原声保留） | 视频 1 + 字幕 1 |

各模式的触发语、判断信号、闸门和细节，见 [`docs/模式说明.md`](docs/模式说明.md)。

### 素材规范（剪辑前）

尽量做到**每个文件夹的素材少而准，不要多而全，不要好坏混装**。这要求拍摄的人自己能识别
哪些片段没拍好、哪些要重拍、哪些可以留下。素材越含糊，粗剪阶段要判断的东西越多，返工也越多。

### 交付形态

产出是**剪映草稿**，不是成片：打开剪映专业版就能看到视频轨 / 音频轨 / 字幕轨，接着精剪即可。
完成后明确回复 `已经粗剪完毕，可以精剪`。

## 目录结构

```
.
├─ README.md
├─ AGENTS.md                     # 协作与提交规则
├─ CHANGELOG.md
├─ VERSION
├─ skills/
│  └─ local-video-rough-cut-jianying/
│     ├─ SKILL.md                # 主技能说明（模式判断、工作流程、边界）
│     ├─ VERSION                 # skill 自身版本（2026.12.03）
│     ├─ CHANGELOG.md
│     ├─ agents/openai.yaml      # 显示名与默认提示词
│     ├─ references/             # 字幕规范、混剪流程、环境路径表、模式细节
│     ├─ scripts/                # 探针 / 转写 / 切点 / 建草稿 / 质检
│     ├─ setup/                  # 换机自检 + 4 个 smoke
│     └─ tools/                  # 变体校验
└─ docs/
   ├─ 模式说明.md                # 五种模式对照、判断信号、闸门
   └─ 安装与验收.md              # 换机安装、工具链、自检与 smoke 期望输出
```

## 快速开始

```powershell
$SK = "$env:USERPROFILE\.agents\skills\local-video-rough-cut-jianying"

# 1) 环境自检（纯标准库，任意 python 都能跑）
python "$SK\setup\check_env.py"

# 2) 语义闸门 smoke（不需要 ffmpeg / 剪映 / 模型）
python "$SK\setup\smoke\smoke_semantic_gate.py"

# 3) 三条媒体验收 smoke：随便给一条真实素材
$video = 'D:\test\任意一条素材.MOV'
& "$env:CUT_TOOLS\jyenv\Scripts\python.exe"  "$SK\setup\smoke\smoke_probe.py" $video
& "$env:CUT_TOOLS\jyenv\Scripts\python.exe"  "$SK\setup\smoke\smoke_draft.py" $video
& "$env:CUT_TOOLS\asrenv\Scripts\python.exe" "$SK\setup\smoke\smoke_asr.py"   $video
```

完整步骤（复制到技能目录、工具链三种装法、要改的路径表）见 [`docs/安装与验收.md`](docs/安装与验收.md)。

## 运行环境

| 组件 | 版本（本机实测） | 用途 |
| --- | --- | --- |
| ffmpeg / ffprobe | 7.1 essentials | 抽帧、转 wav、拼预览 |
| 环境 A `jyenv` | Python 3.12 + pyjianyingdraft 0.3.0、pymediainfo 7.0.1、pillow 13.0.0 | 写剪映草稿 |
| 环境 B `asrenv` | Python 3.12 + faster-whisper 1.2.1、ctranslate2 4.8.2、numpy 2.5.4、av 19.0.1 | 本地语音识别 |
| 模型 | faster-whisper-large-v3-turbo（1.5 GB），可选 small（464 MB） | ASR |
| 剪映专业版 | 11.6 以上（安装记录 11.6.0.14552，本机现检测到 11.8.0.14778） | 打开草稿继续精剪 |

两个 venv **不能合并**（`av` / `numpy` 版本会打架）。

## 环境变量

脚本不读死路径，`scripts/_paths.py` 按这三个变量解析：

| 变量 | 指向 |
| --- | --- |
| `CUT_TOOLS` | 工具链根目录（下面有 `ffmpeg/`、`jyenv/`、`asrenv/`、`models/`） |
| `FFMPEG` | `ffmpeg.exe` 的完整路径（不设则从 `CUT_TOOLS` 推） |
| `CUT_DRAFT_ROOT` | 剪映草稿根目录（剪映「设置 → 草稿位置」） |

换机器时改这三个变量 + `references/env-and-pitfalls.md` 第 1 节那张路径表即可。

## 版本

- 当前 `0.2.0`（仓版本）；内含 skill 版本 `2026.12.03`
- 发布规则：SemVer + `vX.Y.Z` tag

## 相关仓

- [renwei-script-gen](https://github.com/lorelai2005/renwei-script-gen)
- [renwei-video-roughcut](https://github.com/lorelai2005/renwei-video-roughcut)
- [renwei-account-review](https://github.com/lorelai2005/renwei-account-review)
