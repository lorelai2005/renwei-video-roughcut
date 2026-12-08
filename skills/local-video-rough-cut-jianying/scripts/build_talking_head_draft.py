# -*- coding: utf-8 -*-
"""模式 D（一镜到底自剪）/ 模式 A：按 plan.json 渲染保留片段 → 两轨草稿（视频 1 + 字幕 1）→ 字幕型 → 校验。

用法: jyenv\python.exe build_talking_head_draft.py plan.json --name "<草稿名>"
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_remix_lib as lib  # noqa: E402
import pyJianYingDraft as draft  # noqa: E402
from pyJianYingDraft.metadata import FontType  # noqa: E402
from pyJianYingDraft.segment import ClipSettings  # noqa: E402
from pyJianYingDraft.text_segment import TextBorder, TextShadow  # noqa: E402
from subtitle_module import (SUBTITLE_TRACK, promote_draft_to_subtitles,  # noqa: E402
                             subtitle_style, verify_subtitle_draft)

FFMPEG = lib.FFMPEG
SEC = 1_000_000


def us(sec: float) -> int:
    return int(round(sec * SEC))


def unique_name(root: Path, base: str) -> str:
    if not (root / base).exists():
        return base
    n = 1
    while True:
        n += 1
        cand = f"{base.rsplit('_', 1)[0]}_{n:02d}"
        if not (root / cand).exists():
            return cand


def render_clip(src: str, out: Path, t0: float, frames: int, w: int, h: int, fps: int) -> None:
    dur = frames / fps
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"crop={w}:{h},setsar=1")
    cmd = [FFMPEG, "-v", "error", "-y", "-ss", f"{t0:.4f}", "-i", src,
           "-vf", vf, "-r", str(fps), "-frames:v", str(frames),
           "-t", f"{dur + 0.02:.4f}",
           "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-ar", "44100", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"渲染 {out.name} 失败：{r.stderr[-500:]}")


def restyle(draft_dir: Path, plan: dict) -> list[str]:
    dc = draft_dir / "draft_content.json"
    data = json.loads(dc.read_text(encoding="utf-8-sig"))
    subs = plan["subtitles"]
    size = float(plan["subtitle_style"]["size"])
    by_text = {s["text"]: s.get("emphasis") or [] for s in subs}
    warns: list[str] = []
    for mat in data["materials"]["texts"]:
        content = json.loads(mat["content"])
        text = content["text"]
        base = content["styles"][0]
        strokes, font = base.get("strokes", []), base.get("font")
        spans, w = lib.build_styles(text, by_text.get(text, []), size)
        warns += w
        width = lib.style_width_units(spans)
        if width > 132:
            warns.append(f"「{text}」放大后宽度 {width:.1f} > 132，会折行")
        styles = []
        for sp in spans:
            st = {"fill": {"alpha": 1.0,
                           "content": {"render_type": "solid",
                                       "solid": {"alpha": 1.0, "color": sp["color"]}}},
                  "range": sp["range"], "size": sp["size"], "bold": sp["bold"],
                  "italic": False, "underline": False, "strokes": strokes}
            if font:
                st["font"] = font
            styles.append(st)
        content["styles"] = styles
        mat["content"] = json.dumps(content, ensure_ascii=False)
        mat["font_size"] = int(size)
        # 素材级默认色固定白字（强调色只留在行内分段里，避免字幕面板整体改色时被染色）
        mat["text_color"] = "#FFFFFF"
    i = 0
    for track in data["tracks"]:
        for seg in track.get("segments", []):
            if track["type"] == "text":
                seg["render_index"] = 14000 + i
                i += 1
            else:
                seg["render_index"] = 0
            seg["track_render_index"] = 0
    dc.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return warns


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--name", default="")
    ap.add_argument("--root", default=str(lib.DEFAULT_DRAFT_ROOT))
    a = ap.parse_args(argv)

    plan = json.loads(Path(a.plan).read_text(encoding="utf-8-sig"))
    W, H, fps = int(plan["canvas"]["width"]), int(plan["canvas"]["height"]), int(plan["canvas"]["fps"])
    proj = Path(plan["project_dir"])
    clips = proj / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    src = plan["source"]

    # ---- 渲染片段（帧数精确；多渲 3 帧，避免容器时长比 N/fps 短 1µs 导致库报越界）
    placed, cursor = [], 0
    for r in plan["kept_ranges"]:
        f0, f1 = int(round(r["start"] * fps)), int(round(r["end"] * fps))
        frames = f1 - f0
        out = clips / f'{r["id"]}.mp4'
        render_clip(src, out, f0 / fps, frames + 3, W, H, fps)
        real = lib.probe_duration(out)
        if real < frames / fps:
            print(json.dumps({"ok": False, "error": f'{r["id"]} 实际 {real}s < 计划 {frames/fps:.3f}s'},
                             ensure_ascii=False))
            return 3
        placed.append({"id": r["id"], "clip": str(out), "frames": frames,
                       "src_in": round(f0 / fps, 4), "src_out": round(f1 / fps, 4),
                       "t_start": round(cursor / fps, 4), "t_end": round((cursor + frames) / fps, 4)})
        cursor += frames
    total_frames = cursor

    root = Path(a.root)
    if (root / ".locked").exists():
        print(json.dumps({"ok": False, "error": "草稿根目录有 .locked，剪映没退出"}, ensure_ascii=False))
        return 3
    name = unique_name(root, a.name or (proj.name + "_粗剪"))
    script = draft.DraftFolder(str(root)).create_draft(name, W, H, fps, allow_replace=False)
    v_ref, t_ref = script.append_tracks([
        draft.TrackSpec(draft.TrackType.video, "视频"),
        draft.TrackSpec(draft.TrackType.text, SUBTITLE_TRACK),
    ])

    # ---- 视频轨（原声保留，volume=1）
    for p in placed:
        mat = draft.VideoMaterial(p["clip"])
        f0 = int(round(p["t_start"] * fps))
        f1 = f0 + p["frames"]
        seg_dur = lib.f2us(f1, fps) - lib.f2us(f0, fps)
        script.add_segment(draft.VideoSegment(mat, draft.trange(lib.f2us(f0, fps), seg_dur),
                                             source_timerange=draft.trange(0, seg_dur),
                                             volume=1.0, clip_settings=ClipSettings()), v_ref)

    # ---- 字幕轨（实际口播；时间与视频切点同用帧号→微秒映射）
    style = plan["subtitle_style"]
    font = getattr(FontType, style.get("font") or "字语云黑宋", None)
    for s in plan["subtitles"]:
        f0 = int(round(s["start"] * fps))
        f1 = max(f0 + 1, int(round(s["end"] * fps)))
        t0, t1 = lib.f2us(f0, fps), lib.f2us(f1, fps)
        seg = draft.TextSegment(
            s["text"], draft.trange(t0, t1 - t0), font=font,
            style=subtitle_style(size=float(style["size"]), align=1,
                                 max_line_width=float(style["line_max_width"])),
            clip_settings=ClipSettings(transform_y=float(style["y"])),
            border=TextBorder(width=40.0), shadow=TextShadow(distance=5.0))
        seg.add_animation(getattr(draft.TextIntro, "渐显"), duration=us(0.25))
        script.add_segment(seg, t_ref)

    script.save()
    draft_dir = root / name
    warns = restyle(draft_dir, plan)
    rep = promote_draft_to_subtitles(draft_dir)
    ver = verify_subtitle_draft(draft_dir)

    edit_plan = {
        "draft": name, "draft_path": str(draft_dir), "mode": "A",
        "canvas": plan["canvas"], "total_s": round(total_frames / fps, 4),
        "source": src, "source_duration": plan["source_duration"],
        "kept_ranges": placed,
        "removed": {"head_0_to_25.70": "take1 完整一遍 + 起拍前空镜（与 take2 内容重复，取 take2）",
                    "41.5333_to_41.8333": "句间过长停顿 0.30s",
                    "46.5667_to_47.3000": "收尾前过长停顿 0.73s",
                    "49.2333_to_49.4667": "片尾余量"},
        "subtitles": plan["subtitles"], "style_warnings": warns,
    }
    lib.write_json(proj / "edit_plan.json", edit_plan)
    lib.write_json(proj / "source_coverage.json", {
        "source": src, "used": True, "used_ranges": placed,
        "total_used_s": round(total_frames / fps, 4),
        "excluded": [{"range": "0.00–25.70", "reason": "同一台本的 take1（更快、无停顿、产品未上手），粗剪取 take2"}],
    })
    lib.write_json(proj / "media_manifest.json", {
        "source": src, "duration": plan["source_duration"], "width": 720, "height": 1280,
        "fps": 30, "video_codec": "hevc", "audio": "aac 44.1k mono", "readable": True,
    })
    print(json.dumps({"ok": ver["ok"], "draft": name, "path": str(draft_dir),
                      "total_s": edit_plan["total_s"], "clips": len(placed),
                      "subtitles": len(plan["subtitles"]), "promote": rep.as_dict(),
                      "verify": ver, "style_warnings": warns}, ensure_ascii=False, indent=2))
    return 0 if ver["ok"] else 4


if __name__ == "__main__":
    sys.exit(main())
