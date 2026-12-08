# 本机环境与技术约定（env & pitfalls）

本机 2026-10-19 装机实测，所有路径已跑通 smoke。**执行前先读这一页**——下面四条坑每条都能让整条片子返工。

> **换到另一台机器**：见 `setup\README.md`；先跑 `python setup\check_env.py` 自检，再按第 1 节把下面这张表改成新机器的路径。本文其余内容（四个坑、切点规则）与机器无关。

## 一、绝对路径（不要依赖 PATH）

| 组件 | 路径 | 版本 |
|---|---|---|
| ffmpeg | `E:\auto_cut\tools\ffmpeg\ffmpeg.exe` | 7.1-essentials_build |
| ffprobe | `E:\auto_cut\tools\ffmpeg\ffprobe.exe` | 7.1-essentials_build |
| 环境 A（写草稿） | `E:\auto_cut\tools\jyenv\Scripts\python.exe` | Python 3.12.10 + pyjianyingdraft 0.3.0 |
| 环境 B（ASR） | `E:\auto_cut\tools\asrenv\Scripts\python.exe` | Python 3.12.10 + faster-whisper 1.2.1 / ctranslate2 4.8.2 / numpy 2.5.4 / av 19.0.1 |
| 模型 turbo | `E:\auto_cut\tools\models\faster-whisper-large-v3-turbo` | model.bin 1542.9 MB |
| 模型 small | `E:\auto_cut\tools\models\faster-whisper-small` | model.bin 461.1 MB |
| 草稿根目录 | `E:\草稿\JianyingPro Drafts` | 剪映专业版 11.6.0.14552 |
| 人脸模型（模式 B 打码） | `E:\auto_cut\tools\models\cvface\yunet.onnx` | YuNet 2023mar，232 KB |
| OpenCV（打码用） | 装在 `jyenv` 里：`pip install opencv-python-headless` | 5.0.0（np 2.5.4 可共存） |
| yt-dlp（模式 B 抽音频） | `C:\Users\lr286\AppData\Local\Programs\Python\Python312\Scripts\yt-dlp.exe` | 2026.10.21 |
| smoke 脚本 | `E:\auto_cut\tools\smoke\smoke_{probe,draft,asr}.py` | 已跑通 |

- 系统 PATH 里另有 winget 装的 ffmpeg 9.0.2，**流程不用它**，一律走上面的绝对路径。
- 两个 Python 环境**不能合并**（torch/av/numpy 会打架）。不要往 `asrenv` 装 torch/torchaudio/whisperx。

## 二、四个必踩的坑

### 坑 1：`trange` 单位是微秒，不是秒

`pyJianYingDraft` 的 `Timerange` 永远是微秒。传秒进去**不报错**，但每段变成几微秒，剪映里全部塌成 0 帧。

```python
from pyJianYingDraft import SEC          # SEC == 1_000_000
def us(sec: float) -> int:
    return int(round(sec * SEC))
```

自查：`draft_content.json` 的 `duration` 应该是 8 位数（如 `23580000`），**不是** `23`。

### 坑 2：竖拍素材被当成横屏

iPhone/安卓竖拍常见：编码 `1920x1080` + 旋转元数据 `rotation=-90`，实际显示是 1080×1920。只读 coded 宽高会判错。

```python
v = next(s for s in info["streams"] if s["codec_type"] == "video")
rot = next((sd["rotation"] for sd in v.get("side_data_list", []) if "rotation" in sd), None)
portrait = rot in (-90, 270) or v["height"] > v["width"]
W, H = (1080, 1920) if portrait else (1920, 1080)
```

判错后果：竖屏塞进横屏画布 → 两侧黑边，字幕按横屏宽度排版直接溢出。

### 坑 3：`av>=16` 让 ASR 直接崩

`faster_whisper` 默认用 PyAV 打开文件，报
`TypeError: open() got an unexpected keyword argument 'metadata_errors'`。
**不要为此降级 av**，把 PCM 数组直接喂给模型：

```python
import wave, numpy as np
def read_wav(path):                      # 16 kHz 单声道 s16le
    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

segments, info = model.transcribe(read_wav(wav), language="zh",
                                  vad_filter=True, word_timestamps=True,
                                  condition_on_previous_text=False,
                                  initial_prompt="以下是普通话的句子。")
```

`initial_prompt` 必加：不加时 Whisper 常输出**繁体**（实测「還有一天我們三千平方的倉儲店」），会污染字幕。

### 坑 4：剪映打开过的草稿不能再改

打开后生成 `draft_cover.jpg`、`.locked` 等，`draft_content.json` 变密文。所以：

- 脚本只在**生成阶段**写草稿；
- 要改就**换新草稿名重新生成**，绝不覆盖；
- 生成前先 `assert not (draft_dir / ".locked").exists()`；
- 生成前确认剪映已**托盘右键退出**（`Get-Process JianyingPro` 无输出；只关窗口进程还在）。

### 坑 5：`trange()` 的数字参数是**微秒**，传秒会塌成 0 帧并撞 `SegmentOverlap`

`trange(start, duration)` 只接受字符串（`"3.2s"`）或**微秒整数**；传秒（`3.2`）不报错，
但会被 `tim()` 当成 3.2 微秒。结果是片段几乎 0 帧，随后 `add_segment` 抛
`SegmentOverlap [start: …, end: …]`——这个报错看起来像时间重叠，其实是单位错了。

另外：**同一帧号必须映射到同一个微秒值**。用 `int(round(帧号 * 1e6 / fps))` 之类的
二次换算会让相邻片段差 1µs，同样抛 `SegmentOverlap`。统一用 `audio_remix_lib.f2us(帧号, fps)`
（`frame * 1_000_000 // fps`）就不会。

### 坑 6：cv2 读不了**中文路径**下的 onnx

`cv2.FaceDetectorYN.create()` 遇到 `E:\音频混剪\...\yunet.onnx` 会报
`Can't read ONNX file ... ONNXImporter2::parseFile`，不是模型坏了。模型一律放 ASCII 路径
（本机：`E:\auto_cut\tools\models\cvface\yunet.onnx`）。

### 坑 7：平台链接要登录态

`yt-dlp` 抓抖音/视频号常见 `403`/`需要 cookies`。不要反复重试，直接请用户把原视频下载到本地
再用本地文件路径；或提供 `cookies.txt`。`ffmpeg` 直连只对**媒体直链**有效，网页链接永远是 0 字节。

### 坑 8：改台本重剪时复用 `project_dir`，会静默毁掉上一版草稿

草稿里的视频片段是**按绝对路径引用** `<project_dir>\clips\*.mp4` 的。用同一份 `cut_plan` 的目录原地重渲，
`render_cut.py` 会用新的入点/帧数覆盖同名片段 —— 上一版草稿还开着，但画面已经和它的时间轴错开了，
而且**任何脚本都不会报错**（`qc_remix_draft.py` 拿新 plan 对账照样全绿）。

规则：**台本改一次，就换一个新的 `project_dir`**（`广汇羽绒城_混剪` → `..._混剪_台本v2`），旧目录只读保留。
旧草稿要么留给用户继续用，要么让用户自己删。

补救方式只有一个：换新目录重渲 + 换新草稿名重生。已经覆盖掉的片段没有回滚办法。

### 坑 9：剪映自带的 `ffmpeg.exe` 没有 libx264

`C:\Users\<user>\AppData\Local\JianyingPro\Apps\<ver>\ffmpeg.exe` 会报：

```
Unrecognized option 'crf'.
Error splitting the argument list: Option not found
```

那个构建只编了 `h264_mf / h264_nvenc / h264_qsv / h264_amf`，**没有 libx264**。
本机流程一律用 `E:\auto_cut\tools\ffmpeg\ffmpeg.exe`（自带 libx264）。
万一某台机器只有剪映那个构建：`pip install imageio-ffmpeg` 并取 `imageio_ffmpeg.get_ffmpeg_exe()`，
或在脚本里按 `crowd_event_lib.pick_encoder()` 的顺序退回硬件编码（`h264_nvenc -cq` / `h264_mf -b:v`）。

### 坑 10：草稿里的图片素材必须是 `type="photo"`，且要压在视频段上面

往视频轨塞一张 PNG（字幕贴片 / 水印）时，`pyJianYingDraft` 写出来的是 `type="video"`，
剪映那边会当成视频处理（无法按图片时长拉伸、有时直接不显示）。生成后必须后处理：

```python
for m in data["materials"]["videos"]:
    if m["path"].lower().endswith((".png", ".jpg", ".jpeg")):
        m["type"] = "photo"; m["duration"] = total_us; m["has_audio"] = False
for tr in data["tracks"]:
    for seg in tr["segments"]:
        seg["render_index"] = 2 if tr["name"] == "字幕贴图" else 0
```

图片还必须**复制进草稿目录**并把 `path` 指过去——否则用户挪一次工作目录，贴图就丢了。

### 坑 11：`trim` 的帧号，别把「时间轴累计帧」当「素材内帧」

模式 C 实测踩过：写 filter 时用 `s["start_frame"]`（时间轴累计帧）去 `trim=start_frame=`，
结果**每一段都比计划晚切 0.2–0.6s**（第 5 段晚了 6.8s 的一半），但画面看起来「还挺对」，很难肉眼发现。
素材内必须用 `f0 = round(in_s * fps)`、`f1 = f0 + frames`。

自查：把成片和计划都抽同一时刻的帧做归一化互相关，`corr < 0.8` 就是切错位了。

### 坑 12：`f2us` 只能「两端相减」，不能「逐段相加」

`f2us(frame) = frame * 1e6 // fps` 是向下取整，`f2us(a) + f2us(b) ≠ f2us(a+b)`（差 1µs）。
按段累加时长会在剪映里留下 1µs 的缝（虽然肉眼无感，但 QC 的对齐检查会报 false）。
写法：段起点 `t0 = f2us(start_frame)`，段长 `t1 - t0`，其中 `t1 = f2us(end_frame)`。

## 三、其它容易漏的点

| 现象 | 原因 | 处理 |
|---|---|---|
| 草稿列表不刷新 | 外部生成的草稿不自动出现 | 首页点刷新；还不行托盘退出重启剪映 |
| `force_apply_line_max_width` 恒 false | 库导出写死 | 生成后改 JSON：置 true、`line_max_width=0.82`、`line_feed=1`（见 SKILL.md 第 8 步） |
| `drawtext` 字体/文本路径报错 | 中文路径 + `C:` 冒号被滤镜吃掉 | 字体和文本复制到工作目录，`cwd` 切进去，用相对路径 |
| 剪映换版本后打不开 | 草稿格式随版本变 | 先跑 `smoke_draft.py`，能打开再跑真素材 |
| 出现 `trange_seconds` | 装到了另一个发行版 | 0.3.0 只有 `trange(start, duration)`，重装 |
| 字幕比画面「慢半拍」 | 逐段取整误差累积 | 时间轴先按帧量化再相减（`audio_remix_lib.timeline` 已做），字幕时间用 `f2us` 对齐 |
| 打码闪烁/跳格 | 单帧检测抖动 | 缺帧保持 8 帧 + 位置指数平滑（`FaceMasker` 已内置） |

## 四、一条命令自检

```powershell
$env:PYTHONIOENCODING='utf-8'
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "E:\auto_cut\tools\smoke\smoke_probe.py"
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "E:\auto_cut\tools\smoke\smoke_draft.py"
& "E:\auto_cut\tools\asrenv\Scripts\python.exe"  "E:\auto_cut\tools\smoke\smoke_asr.py"
```

模式 B 的脚本链自检（用现成素材跑一遍，全绿再动真项目）：

```powershell
$SK = "C:\Users\lr286\.agents\skills\local-video-rough-cut-jianying\scripts"
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "$SK\extract_source_audio.py" "<本地视频或链接>" -o work\v.m4a --trim-to 30.4
& "E:\auto_cut\tools\asrenv\Scripts\python.exe"  "$SK\transcribe_audio.py" work\v.m4a -o work\asr.json --model small
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "$SK\index_footage.py" "<素材目录>" -o work\index --step 2
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "$SK\render_cut.py" proj\cut_plan.json
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "$SK\build_remix_draft.py" proj\cut_plan.json
& "E:\auto_cut\tools\jyenv\Scripts\python.exe"   "$SK\qc_remix_draft.py" "E:\草稿\JianyingPro Drafts\<草稿名>" --plan proj\cut_plan.json
```

期望：`render_cut` 输出 `total_s` = 音频时长；`build_remix_draft` 输出 `ok: true`；`qc_remix_draft` 输出 `ok: true` 且切点偏差全为 `0.0`。

期望依次：`coded 1728x3072 … 1080 1920` / `canvas … dur_us 3000000` / 带时间码中文 + `language zh`。
