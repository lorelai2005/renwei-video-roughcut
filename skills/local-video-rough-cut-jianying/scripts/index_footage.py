# -*- coding: utf-8 -*-
"""把素材目录做成「缩略图时间索引」，用来判断每个镜头的画面内容（选镜头的依据）。

音频二创混剪里，配画只能靠画面内容判断，光看文件名或时长不够。本脚本把每个视频
按固定步长抽帧、打上「文件名 + 时间码」水印、拼成 5×4 的拼版图，agent 直接看图就能
说出「哪位顾客在镜子前 / 谁在结账 / 哪段是多人」并记下入点。

用法（写草稿的 jyenv 即可，只需要 ffmpeg）
------------------------------------------
    python scripts\\index_footage.py "C:\\素材\\混剪视频" -o work\\index
    python scripts\\index_footage.py "C:\\素材" -o work\\index --step 1.5
    # 只看指定片段（秒）：
    python scripts\\index_footage.py "C:\\素材" -o work\\index --windows "IMG_8604.MOV:20-40,IMG_8626.MOV:0-12"

产物
----
    work\\index\\frames\\001.jpg ...   单帧
    work\\index\\sheet_1.jpg ...       5×4 拼版（每格标注 文件名 + 时间码）
    work\\index\\source_manifest.json  每个视频：时长 / 分辨率 / 是否竖拍 / 有无音轨 / 帧数
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: E402

FFMPEG = _paths.ffmpeg()
FFPROBE = _paths.ffprobe()
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi"}


def probe(path: Path) -> dict:
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,codec_name,width,height",
                        "-of", "json", str(path)], capture_output=True, text=True)
    o = json.loads(r.stdout or "{}")
    info = {"file": path.name, "duration_s": round(float(o.get("format", {}).get("duration") or 0), 2)}
    for s in o.get("streams", []):
        if s.get("codec_type") == "video":
            info.update(w=int(s.get("width") or 0), h=int(s.get("height") or 0),
                        video=s.get("codec_name"))
        elif s.get("codec_type") == "audio":
            info["audio"] = s.get("codec_name")
    info["portrait"] = bool(info.get("h", 1) > info.get("w", 1))
    return info


def parse_windows(spec: str) -> dict[str, list[tuple[float, float]]]:
    out: dict[str, list[tuple[float, float]]] = {}
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        name, rng = item.rsplit(":", 1)
        a, b = rng.split("-")
        out.setdefault(name, []).append((float(a), float(b)))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="素材缩略图时间索引（选镜头用）")
    ap.add_argument("source_dir")
    ap.add_argument("-o", "--out", required=True, help="索引输出目录")
    ap.add_argument("--step", type=float, default=2.0, help="长片抽帧步长（秒），默认 2.0")
    ap.add_argument("--short-step", type=float, default=1.0, help="短片(<15s)抽帧步长")
    ap.add_argument("--min-frames", type=int, default=2)
    ap.add_argument("--max-frames", type=int, default=120, help="全片总帧数上限，超出自动放大步长")
    ap.add_argument("--windows", default="", help='只取指定区间 "a.mp4:20-40,b.mov:0-12"')
    ap.add_argument("--cols", type=int, default=5)
    ap.add_argument("--rows", type=int, default=4)
    args = ap.parse_args(argv)

    src = Path(args.source_dir)
    if not src.is_dir():
        print(json.dumps({"ok": False, "error": f"目录不存在：{src}"}, ensure_ascii=False))
        return 2
    files = sorted([p for p in src.iterdir() if p.suffix.lower() in VIDEO_EXT])
    if not files:
        print(json.dumps({"ok": False, "error": "目录里没有视频"}, ensure_ascii=False))
        return 2

    out = Path(args.out)
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for p in frames_dir.glob("*.jpg"):
        p.unlink()

    manifest, plan = [], []
    for p in files:
        info = probe(p)
        manifest.append(info)
        dur = info["duration_s"]
        wins = parse_windows(args.windows).get(p.name) if args.windows else None
        if wins:
            for a, b in wins:
                t = a
                while t < min(b, dur):
                    plan.append((p, round(t, 2)))
                    t += args.short_step
            continue
        step = args.step if dur >= 15 else args.short_step
        t, n = step * 0.5, 0
        while t < dur - 0.05:
            plan.append((p, round(t, 2)))
            n += 1
            t += step
        if n < args.min_frames and dur > 0.3:
            plan.append((p, round(dur * 0.5, 2)))
    if len(plan) > args.max_frames:
        keep = max(1, len(plan) // args.max_frames + 1)
        plan = plan[::keep]

    labels = []
    for i, (p, t) in enumerate(plan, 1):
        tag = p.stem.replace("IMG_", "").replace("(1)", "")[:10]
        label = f"{tag} {t:.1f}s"
        vf = ("scale=300:450:force_original_aspect_ratio=decrease,"
              "pad=300:450:(ow-iw)/2:(oh-ih)/2:color=0x202020,"
              f"drawtext=text='{label}':x=6:y=6:fontsize=24:fontcolor=yellow:"
              "box=1:boxcolor=black@0.65:boxborderw=4")
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", str(t), "-i", str(p), "-frames:v", "1",
                            "-vf", vf, "-q:v", "3", str(frames_dir / f"{i:03d}.jpg")],
                           cwd=str(out), capture_output=True, text=True)
        if r.returncode == 0:
            labels.append({"n": i, "file": p.name, "t": t})

    per_sheet = args.cols * args.rows
    sheets = []
    for si in range(0, len(labels), per_sheet):
        start = si + 1
        cnt = min(per_sheet, len(labels) - si)
        sheet = out / f"sheet_{si // per_sheet + 1}.jpg"
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-framerate", "1", "-start_number", str(start),
                            "-i", str(frames_dir / "%03d.jpg"), "-frames:v", "1",
                            "-vf", f"tile={args.cols}x{args.rows}:padding=4:color=0x101010",
                            "-q:v", "3", str(sheet)], capture_output=True, text=True)
        if r.returncode == 0:
            sheets.append({"sheet": sheet.name, "frames": [l for l in labels[si:si + cnt]]})

    result = {"ok": True, "source_dir": str(src), "clips": manifest,
              "frame_count": len(labels), "sheets": sheets}
    (out / "source_manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    print(json.dumps({"ok": True, "clips": len(manifest), "frames": len(labels),
                      "sheets": [s["sheet"] for s in sheets]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
