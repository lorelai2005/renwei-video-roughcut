# -*- coding: utf-8 -*-
"""按 cut_plan 裁出成片片段：统一画幅 + 人脸打码 + 帧数精确到切点。

用法（写草稿的 jyenv，需要 opencv-python-headless）
---------------------------------------------------
    python scripts\\render_cut.py proj\\cut_plan.json
    python scripts\\render_cut.py proj\\cut_plan.json --only 03_nanti,04_fuqian
    python scripts\\render_cut.py proj\\cut_plan.json --no-mask

产物
----
    <project_dir>\\clips\\<id>.mp4        每段一个片段（无音轨，帧数=切点算出来的帧数）
    <project_dir>\\render_report.json     每段的入点/帧数/打码帧数/对应文案，供建草稿与交付说明引用
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_remix_lib as lib  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="按 cut_plan 渲染统一画幅 + 打码片段")
    ap.add_argument("plan")
    ap.add_argument("--only", default="", help="只渲染这些 id，逗号分隔")
    ap.add_argument("--no-mask", action="store_true", help="不给人脸打码")
    ap.add_argument("--crf", type=int, default=18)
    args = ap.parse_args(argv)

    plan = lib.load_plan(args.plan)
    proj = Path(plan["project_dir"])
    src_dir = Path(plan["source_dir"]) if plan["source_dir"] else None
    clips_dir = proj / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    only = {t.strip() for t in args.only.split(",") if t.strip()}

    w = int(plan["canvas"]["width"])
    h = int(plan["canvas"]["height"])
    fps = int(plan["canvas"]["fps"])
    tl = lib.timeline(plan)

    rep_path = proj / "render_report.json"
    report = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.exists() else []
    if only:
        report = [r for r in report if r["id"] not in only]

    masker = None if args.no_mask else lib.FaceMasker(w, h)
    for item in tl:
        shot = item["shot"]
        sid = shot.get("id") or f'shot{item["start"]:05.2f}'
        if only and sid not in only:
            continue
        src = Path(shot["src"])
        if not src.is_absolute() and src_dir:
            src = src_dir / src
        if not src.exists():
            print(json.dumps({"ok": False, "error": f"源片不存在：{src}"}, ensure_ascii=False))
            return 2
        out = clips_dir / f"{sid}.mp4"
        proc = subprocess.Popen(
            [lib.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
             "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-an",
             "-c:v", "libx264", "-preset", "medium", "-crf", str(args.crf),
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        n = masked = 0
        for frame in lib.iter_frames(lib.decode_cmd(src, float(shot.get("in_s", 0.0)),
                                                    item["frames"], w, h, fps), w, h):
            n += 1
            if masker and shot.get("mask", "face") == "face" and masker.apply(frame):
                masked += 1
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "ignore")
        if proc.wait() != 0:
            print(json.dumps({"ok": False, "error": f"{sid} 编码失败：{err[-400:]}"}, ensure_ascii=False))
            return 3
        # 重渲同一段时先删掉旧记录，否则 render_report.json 会累积重复条目、total_s 翻倍
        report = [r for r in report if r.get("id") != sid]
        report.append({"id": sid, "src": src.name, "in_s": shot.get("in_s", 0.0),
                       "frames": n, "dur_s": round(n / fps, 3), "frames_masked": masked,
                       "timeline_s": [item["start"], item["end"]],
                       "voiceover": shot.get("voiceover", ""), "picture": shot.get("picture", ""),
                       "out": str(out)})
        print(json.dumps(report[-1], ensure_ascii=False))

    report.sort(key=lambda r: r["timeline_s"][0])
    lib.write_json(rep_path, report)
    total = sum(r["frames"] for r in report) / fps
    print(json.dumps({"ok": True, "clips": len(report), "total_s": round(total, 3),
                      "report": str(rep_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
