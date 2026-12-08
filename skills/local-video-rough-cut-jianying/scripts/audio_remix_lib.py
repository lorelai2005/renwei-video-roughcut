# -*- coding: utf-8 -*-
"""音频二创混剪的公共库：读 cut_plan、算时间轴、打码、画幅归一、字幕行内样式。

`cut_plan.json` 的约定（render_cut / build_remix_draft / qc 三个脚本共用）
-------------------------------------------------------------------------
{
  "audio":       "audio/口播.m4a",          # 必填，相对 project_dir 或绝对路径
  "source_dir":  "C:/素材/混剪视频",         # 必填，竖拍/横拍判断与裁切都从这里取源片
  "project_dir": "E:/音频混剪/xxx_素材",      # 必填，生成的片段与草稿素材目录
  "canvas":      {"width":1080,"height":1920,"fps":30},
  "subtitle_style": {"size":11,"y":-0.34,"line_max_width":0.82},
  "subtitles": [                              # 必填，来自 ASR 的实际口播，断句后 7-12 字
      {"start":0.0,"end":1.95,"text":"为什么很多人放弃网购",
       "emphasis":[["网购","#FFDE00",1.3]]}   # 可选：行内语义强调（子串必须出现在 text 里）
  ],
  "shots": [                                  # 必填，按顺序铺满整条时间线
      {"id":"01_jindian","src":"IMG_8604(1).MOV","lines":[0,1],"in_s":0.3,
       "voiceover":"为什么很多人放弃网购/回归实体店","picture":"顾客进店","mask":"face"}
  ]
}

时间轴规则（关键）
------------------
**镜头切点 = 字幕切点**。第 i 个镜头的起点取 `subtitles[lines[0]].start`，终点取下一个镜头的起点
（最后一个镜头到音频时长）。这样「画面换」和「文案换」永远同时发生，不会出现一句文案横跨
两个不相干画面 —— 这是音频二创混剪最容易翻车的地方。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import _paths

FFMPEG = _paths.ffmpeg()
FFPROBE = _paths.ffprobe()
YUNET = _paths.yunet()
YUNET_URL = _paths.yunet_url()
DEFAULT_DRAFT_ROOT = _paths.draft_root()

DEFAULT_STYLE = {"size": 11.0, "y": -0.34, "line_max_width": 0.82, "font": "字语云黑宋"}
# font 可写 None：不指定字体文件，用剪映当前默认字体（macOS 上没有「字语云黑宋」时用它）
PALETTE = {"#FFF589", "#FFDE00", "#59BAC9", "#FDF6C9", "#FFBF17", "#B71C1C"}
WHITE = (1.0, 1.0, 1.0)


# ------------------------------------------------------------------ 基础
def probe_duration(path: Path) -> float:
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        return round(float(r.stdout.strip()), 4)
    except Exception:
        return 0.0


def probe_size(path: Path) -> tuple[int, int]:
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height:stream_side_data=rotation",
                        "-of", "json", str(path)], capture_output=True, text=True)
    o = json.loads(r.stdout or "{}")
    st = (o.get("streams") or [{}])[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    for sd in st.get("side_data_list") or []:
        if float(sd.get("rotation") or 0) in (90.0, 270.0, -90.0):
            w, h = h, w
    return w, h


def hex_to_rgb01(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def rgb_to_hex(c) -> str:
    return "#%02X%02X%02X" % tuple(round(max(0.0, min(1.0, float(x))) * 255) for x in c[:3])


# ------------------------------------------------------------------ plan
def load_plan(plan_path: str | Path) -> dict:
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8-sig"))
    for key in ("audio", "subtitles", "shots"):
        if key not in plan:
            raise ValueError(f"cut_plan 缺字段：{key}")
    proj = Path(plan["project_dir"]).resolve()
    plan["project_dir"] = str(proj)
    audio = Path(plan["audio"])
    if not audio.is_absolute():
        audio = proj / audio
    plan["audio_path"] = str(audio.resolve())
    plan.setdefault("source_dir", "")
    plan.setdefault("canvas", {"width": 1080, "height": 1920, "fps": 30})
    style = dict(DEFAULT_STYLE)
    style.update(plan.get("subtitle_style") or {})
    plan["subtitle_style"] = style
    plan["audio_duration"] = probe_duration(Path(plan["audio_path"]))
    if plan["audio_duration"] <= 0:
        raise ValueError(f"音频不可读：{plan['audio_path']}")
    return plan


def frame_quantize(t: float, fps: int) -> float:
    """把秒吸附到最近的整帧：视频切点和字幕时间都用它，保证两者逐帧重合。"""
    return round(float(t) * fps) / fps


def f2us(frame: int, fps: int) -> int:
    """帧号 → 微秒（向下取整）。同一帧号永远映射到同一个微秒值，
    所以相邻片段的首尾严格相接，不会因为四舍五入差 1µs 触发剪映的 SegmentOverlap。"""
    return int(frame) * 1_000_000 // fps


def timeline(plan: dict) -> list[dict]:
    """按「镜头切点=字幕切点」算出每个镜头的时间轴位置与帧数。

    边界先量化到整帧再相减，避免逐段取整误差累积（12 段会累积到 2 帧，字幕看起来「慢半拍」）。
    同时给出 start_us / dur_us，建草稿时直接用整数微秒，不做二次换算。
    """
    subs = plan["subtitles"]
    fps = int(plan["canvas"]["fps"])
    total = plan["audio_duration"]
    bframes = []
    for shot in plan["shots"]:
        lines = shot.get("lines")
        if not lines:
            raise ValueError(f'镜头 {shot.get("id")} 缺 lines（该镜头覆盖的字幕下标区间）')
        idx = int(lines[0])
        if not 0 <= idx < len(subs):
            raise ValueError(f'镜头 {shot.get("id")} 的 lines[0]={idx} 超出字幕范围')
        bframes.append(int(round(float(subs[idx]["start"]) * fps)))
    bframes.append(int(round(total * fps)))
    out = []
    for i, shot in enumerate(plan["shots"]):
        frames = bframes[i + 1] - bframes[i]
        if frames <= 0:
            raise ValueError(f'镜头 {shot.get("id")} 时长为 0，检查 lines 顺序')
        s_us, e_us = f2us(bframes[i], fps), f2us(bframes[i + 1], fps)
        out.append({"shot": shot, "start": round(bframes[i] / fps, 6),
                    "end": round(bframes[i + 1] / fps, 6),
                    "frames": frames, "dur": round(frames / fps, 6),
                    "start_us": s_us, "dur_us": e_us - s_us})
    return out


# ------------------------------------------------------------------ 画面
def decode_cmd(src: Path, t_in: float, frames: int, w: int, h: int, fps: int) -> list[str]:
    """统一画幅：竖拍铺满裁切；横拍等比缩到画布宽 + 同画面模糊补上下（不丢画面）。"""
    dur = frames / fps
    base = [FFMPEG, "-v", "error", "-ss", f"{t_in:.3f}", "-t", f"{dur + 0.8:.3f}",
            "-i", str(src), "-an"]
    tail = ["-frames:v", str(frames), "-r", str(fps), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    sw, sh = probe_size(src)
    if sw and sh and sw < sh:
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={w}:{h},setsar=1")
        return base + ["-vf", vf] + tail
    fc = (f"[0:v]split=2[bg][fg];"
          f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,"
          f"crop={w}:{h},gblur=sigma=32,eq=brightness=-0.09:saturation=0.9[bgo];"
          f"[fg]scale={w}:-2:flags=lanczos[fgo];"
          f"[bgo][fgo]overlay=(W-w)/2:(H-h)/2,setsar=1")
    return base + ["-filter_complex", fc] + tail


def iter_frames(cmd: list[str], w: int, h: int):
    import numpy as np
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=10 ** 8)
    n = w * h * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3).copy()
    finally:
        p.stdout.close()
        p.wait()


class FaceMasker:
    """YuNet 逐帧人脸检测 + 马赛克。缺帧保持 8 帧、位置做指数平滑，避免闪烁和抖动。"""

    def __init__(self, w: int, h: int, score: float = 0.62, hold: int = 8):
        import cv2
        if not Path(YUNET).exists():
            _download_yunet()
        # cv2 读不了中文路径的 onnx，务必放 ASCII 路径
        self.cv2 = cv2
        self.det = cv2.FaceDetectorYN.create(YUNET, "", (w, h), 0.6, 0.3, 5000)
        self.w, self.h = w, h
        self.score, self.hold_max = score, hold
        self.prev: list[tuple[float, float, float, float]] = []
        self.hold = 0

    def _pixelate(self, img, box, blocks):
        cv2 = self.cv2
        x0, y0, x1, y1 = box
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(self.w, x1), min(self.h, y1)
        if x1 - x0 < 10 or y1 - y0 < 10:
            return
        roi = img[y0:y1, x0:x1]
        h, w = roi.shape[:2]
        sm = cv2.resize(roi, (max(1, w // blocks), max(1, h // blocks)), interpolation=cv2.INTER_AREA)
        img[y0:y1, x0:x1] = cv2.resize(sm, (w, h), interpolation=cv2.INTER_NEAREST)

    def apply(self, frame) -> bool:
        _, faces = self.det.detect(frame)
        cur = []
        if faces is not None:
            for f in faces:
                if float(f[-1]) < self.score:
                    continue
                x, y, w, h = [float(v) for v in f[:4]]
                cur.append((x + w / 2, y + h / 2, w, h))
        if cur:
            merged = []
            for c in cur:
                best, bd = None, 1e9
                for p in self.prev:
                    d = (c[0] - p[0]) ** 2 + (c[1] - p[1]) ** 2
                    if d < bd:
                        bd, best = d, p
                if best is not None and bd < (max(c[2], best[2]) * 1.6) ** 2:
                    merged.append(tuple(0.55 * c[i] + 0.45 * best[i] for i in range(4)))
                else:
                    merged.append(c)
            self.prev, self.hold = merged, self.hold_max
        elif self.hold > 0:
            self.hold -= 1
        else:
            self.prev = []
        for (cx, cy, w, h) in self.prev:
            px, py = w * 0.24, h * 0.26
            box = (int(cx - w / 2 - px), int(cy - h / 2 - py),
                   int(cx + w / 2 + px), int(cy + h / 2 + py * 1.15))
            self._pixelate(frame, box, max(8, int(round((box[2] - box[0]) / 13))))
        return bool(self.prev)


def _download_yunet() -> None:
    target = Path(YUNET)
    if not _paths._looks_ascii(target):
        target = Path("/tmp/cvface/yunet.onnx") if _paths.IS_MAC else Path.home() / "cvface" / "yunet.onnx"
    target.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", YUNET_URL, str(target)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not target.exists() or target.stat().st_size < 50_000:
        raise RuntimeError(f"YuNet 人脸模型下载失败，请手工放到 {target} 并 export YUNET=<该路径>")
    globals()["YUNET"] = str(target)


# ------------------------------------------------------------------ 字幕样式
def build_styles(text: str, emphasis: list, size: float) -> tuple[list[dict], list[str]]:
    """把一条字幕拆成「行内分段样式」：白字打底 + 强调段换色放大加粗。

    返回 (styles, warnings)。强调子串找不到时记 warning 并跳过，不静默错位。
    """
    warns, spans, pos = [], [], 0
    for item in emphasis or []:
        sub, color, mult = item[0], item[1], float(item[2])
        idx = text.find(sub, pos)
        if idx < 0:
            warns.append(f"强调串「{sub}」不在「{text}」里，已跳过")
            continue
        if color.upper() not in PALETTE:
            warns.append(f"强调色 {color} 不在 spec 调色板，已跳过")
            continue
        if idx > pos:
            spans.append((pos, idx, size, WHITE, False))
        spans.append((idx, idx + len(sub), round(size * mult, 2), hex_to_rgb01(color), True))
        pos = idx + len(sub)
    if pos < len(text) or not spans:
        spans.append((pos, len(text), size, WHITE, False))
    styles = [{"range": [a, b], "size": s, "color": list(c), "bold": bold}
              for (a, b, s, c, bold) in spans if b > a]
    return styles, warns


def style_width_units(styles: list[dict]) -> float:
    """放大后单条宽度（字号单位）。规范要求 ≤132（=12 字 × 11 号）。"""
    return sum((st["range"][1] - st["range"][0]) * st["size"] for st in styles)


def write_json(path: str | Path, payload) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

