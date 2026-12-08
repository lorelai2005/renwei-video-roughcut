# -*- coding: utf-8 -*-
"""模式 C（人流火爆卡）公共库：预设、计划、探测、编码器选择。

被 crowd_event_caption.py / crowd_event_cut.py / crowd_event_draft.py 共用。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: E402

SKILL = Path(__file__).resolve().parent.parent
PRESET = SKILL / "references" / "crowd-event-caption-preset.json"
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]
TARGET_MEAN_DB = -28.0


# ---------------------------------------------------------------- 基础工具
def us(sec: float) -> int:
    return int(round(sec * 1_000_000))


def f2us(frame: int, fps: int) -> int:
    return frame * 1_000_000 // fps


def hex_rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def load_preset(path: str | Path | None = None) -> dict:
    p = Path(path) if path else PRESET
    if not p.exists():
        raise SystemExit(f"找不到字幕预设：{p}")
    return json.loads(p.read_text(encoding="utf-8"))


def font_path(explicit: str | None = None) -> str:
    cands = [explicit, load_preset().get("font_file_windows")] + FONT_CANDIDATES
    for c in cands:
        if c and Path(c).exists():
            return str(c)
    raise SystemExit("找不到可用中文字体：请用 --font 指定一个 .ttf/.ttc")


# ---------------------------------------------------------------- ffmpeg
def ffmpeg() -> str:
    return _paths.ffmpeg()


def ffprobe() -> str:
    return _paths.ffprobe()


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        tail = (p.stderr or "")[-2500:]
        raise SystemExit(f"命令失败（{p.returncode}）：\n{' '.join(cmd[:6])} …\n{tail}")
    return p


_PROBE_CACHE: dict[str, dict] = {}


def probe(path: str | Path) -> dict:
    path = str(path)
    if path in _PROBE_CACHE:
        return _PROBE_CACHE[path]
    p = run([ffprobe(), "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", path])
    info = json.loads(p.stdout)
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    a = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    if v is None:
        raise SystemExit(f"没有视频流：{path}")
    rot = None
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    num, _, den = (v.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1)
    portrait = rot in (-90, 270) or int(v["height"]) > int(v["width"])
    d = dict(path=path, duration=float(info["format"]["duration"]),
             fps=round(fps, 3), has_audio=a is not None,
             width=int(v["width"]), height=int(v["height"]),
             rotation=rot, portrait=portrait,
             audio_rate=int(a["sample_rate"]) if a else 0,
             audio_channels=int(a["channels"]) if a else 0)
    _PROBE_CACHE[path] = d
    return d


def pick_encoder(ff: str | None = None) -> tuple[str, str]:
    """返回 (编码器名, 对应质量参数名)。优先 libx264，其次硬件编码。"""
    out = run([ff or ffmpeg(), "-hide_banner", "-encoders"], check=False).stdout or ""
    for name, qflag in (("libx264", "crf"), ("h264_nvenc", "cq"),
                        ("h264_qsv", "global_quality"), ("h264_mf", "b_vbr")):
        if re.search(rf"\b{name}\b", out):
            return name, qflag
    raise SystemExit("这个 ffmpeg 没有可用 H.264 编码器")


def mean_volume_db(path: str | Path, start: float, dur: float) -> float | None:
    p = run([ffmpeg(), "-hide_banner", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
             "-i", str(path), "-af", "volumedetect", "-f", "null", "-"], check=False)
    m = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", p.stderr or "")
    return float(m.group(1)) if m else None


# ---------------------------------------------------------------- 计划文件
REQUIRED_SEG = ("src", "in", "dur")


def load_plan(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"找不到计划文件：{p}")
    plan = json.loads(p.read_text(encoding="utf-8-sig"))
    plan.setdefault("canvas", [1080, 1920])
    plan.setdefault("fps", 30)
    plan.setdefault("audio", "none")
    segs = plan.get("segments") or []
    if not segs:
        raise SystemExit("plan.segments 为空")
    fps = int(plan["fps"])
    base = p.parent
    total = 0
    out = []
    for i, s in enumerate(segs, 1):
        for k in REQUIRED_SEG:
            if k not in s:
                raise SystemExit(f"第 {i} 段缺字段 {k}：{s}")
        src = Path(str(s["src"])).expanduser()
        if not src.is_absolute():
            src = (base / src).resolve()
        if not src.exists():
            raise SystemExit(f"第 {i} 段素材不存在：{src}")
        pr = probe(src)
        in_s = float(s["in"])
        n_frames = max(1, int(round(float(s["dur"]) * fps)))
        if in_s + n_frames / fps > pr["duration"] + 0.2:
            raise SystemExit(
                f"第 {i} 段超出素材长度：in={in_s} dur={n_frames / fps:.3f} "
                f"> {pr['duration']:.2f}s（{src.name}）")
        out.append(dict(order=i, label=s.get("label", f"镜{i}"), src=str(src),
                        in_s=in_s, frames=n_frames, dur_s=round(n_frames / fps, 3),
                        start_frame=total, end_frame=total + n_frames,
                        probe=pr, note=s.get("note", "")))
        total += n_frames
    plan["_segments"] = out
    plan["_total_frames"] = total
    plan["_total_s"] = round(total / fps, 3)
    plan["_fps"] = fps
    if plan.get("caption"):
        cp = Path(str(plan["caption"])).expanduser()
        plan["caption"] = str(cp if cp.is_absolute() else (base / cp).resolve())
    return plan


def check_plan_shape(plan: dict) -> list[str]:
    """§5 的硬项里能机器判的那几条，返回告警列表。"""
    warns: list[str] = []
    segs = plan["_segments"]
    n, tot = len(segs), plan["_total_s"]
    if not (4 <= n <= 6):
        warns.append(f"镜头数 {n}，规范是 4–6")
    if not (12.0 <= tot <= 15.0):
        warns.append(f"总长 {tot:.2f}s，规范是 12–15s")
    durs = [s["dur_s"] for s in segs]
    longs = [d for d in durs if d >= 5.0]
    if len(longs) != 1:
        warns.append(f"≥5s 的长镜有 {len(longs)} 个，规范是恰好 1 个且在结尾")
    elif abs(durs[-1] - longs[0]) > 1e-6:
        warns.append("长镜不在结尾")
    short = [d for d in durs[:-1] if d > 3.0]
    if short:
        warns.append(f"前段有超过 3s 的镜头：{short}（规范 1.3–2.4s）")
    tilt = [s for s in segs if not s["probe"]["portrait"]]
    if tilt:
        warns.append(f"有非竖屏素材：{[Path(s['src']).name for s in tilt]}")
    return warns


def fmt_report(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False, indent=2)
