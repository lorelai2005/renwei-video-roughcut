# -*- coding: utf-8 -*-
"""把「片段 + 原生配音音轨 + 实际口播字幕」拼成剪映草稿（视频 1 / 音频 1 / 字幕 1）。

前置：`render_cut.py` 已按同一个 cut_plan 渲染好 `<project_dir>\\clips\\*.mp4`。

用法
----
    python scripts\\build_remix_draft.py proj\\cut_plan.json
    python scripts\\build_remix_draft.py proj\\cut_plan.json --name "三彩女装_秋冬穿搭混剪_02"

脚本会自己：建草稿 → 铺三条轨 → 把字幕升级成剪映「字幕」型（type=subtitle）→ 校验 → 打印报告。
草稿名重复时自动追加序号，不覆盖已有草稿。
"""
from __future__ import annotations

import argparse
import json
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

ROOT = lib.DEFAULT_DRAFT_ROOT
SEC = 1_000_000


def us(sec: float) -> int:
    return int(round(sec * SEC))


def unique_name(folder: Path, base: str) -> str:
    if not (folder / base).exists():
        return base
    n = 1
    while True:
        n += 1
        cand = f"{base.rsplit('_', 1)[0]}_{n:02d}"
        if not (folder / cand).exists():
            return cand


def restyle(draft_dir: Path, plan: dict) -> list[str]:
    """把每条字幕的 content.styles 拆成行内分段（白字打底 + 强调段换色放大）。"""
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="音频二创混剪：生成三轨剪映草稿")
    ap.add_argument("plan")
    ap.add_argument("--name", default="", help="草稿名，默认取 project_dir 目录名 + _粗剪")
    ap.add_argument("--root", default=str(ROOT), help="草稿根目录")
    args = ap.parse_args(argv)

    plan = lib.load_plan(args.plan)
    proj = Path(plan["project_dir"])
    tl = lib.timeline(plan)
    style = plan["subtitle_style"]
    name_base = args.name or (proj.name.replace("_素材", "") + "_粗剪")

    # ---- 片段齐不齐
    missing = [it["shot"]["id"] for it in tl if not (proj / "clips" / f'{it["shot"]["id"]}.mp4').exists()]
    if missing:
        print(json.dumps({"ok": False, "error": "以下片段还没渲染，先跑 render_cut.py", "missing": missing},
                         ensure_ascii=False))
        return 2

    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    name = unique_name(root, name_base)
    script = draft.DraftFolder(str(root)).create_draft(
        name, int(plan["canvas"]["width"]), int(plan["canvas"]["height"]),
        int(plan["canvas"]["fps"]), allow_replace=False)
    v_ref, a_ref, t_ref = script.append_tracks([
        draft.TrackSpec(draft.TrackType.video, "视频"),
        draft.TrackSpec(draft.TrackType.audio, "音频"),
        draft.TrackSpec(draft.TrackType.text, SUBTITLE_TRACK),
    ])

    # ---- 视频轨（片段原声静音，声音全部来自音频轨）
    # 时间全部走整数微秒（frame → µs 固定映射），相邻片段严格首尾相接，不会因四舍五入重叠
    for it in tl:
        sid = it["shot"]["id"]
        clip = proj / "clips" / f"{sid}.mp4"
        real = lib.probe_duration(clip)
        if abs(real - it["dur"]) > 1.5 / plan["canvas"]["fps"]:
            print(json.dumps({"ok": False, "error": f"{sid} 实际 {real}s 与计划 {it['dur']}s 不符，重跑 render_cut"},
                             ensure_ascii=False))
            return 3
        mat = draft.VideoMaterial(str(clip))
        # 注意：trange 的数字参数是**微秒**（传秒不报错但会塌成 0 帧）
        script.add_segment(draft.VideoSegment(mat, draft.trange(it["start_us"], it["dur_us"]),
                                             volume=0.0, clip_settings=ClipSettings()), v_ref)

    # ---- 音频轨（原生配音）
    # 坑：ffprobe 的 format.duration 与库自己探测的素材时长可差 1ms 级（如 34.4115 vs 34.4110），
    # 直接用 plan 的时长会抛「截取的素材时间范围超出素材时长」。按素材实际时长夹一下，少 1ms 听不出来。
    audio = draft.AudioMaterial(plan["audio_path"])
    audio_us = min(us(plan["audio_duration"]), int(audio.duration))
    if audio_us <= 0:
        print(json.dumps({"ok": False, "error": f"音频素材时长为 0：{plan['audio_path']}"},
                         ensure_ascii=False))
        return 3
    script.add_segment(draft.AudioSegment(audio, draft.trange(0, audio_us), volume=1.0), a_ref)

    # ---- 字幕轨（口播实际内容；时间同样吸附到整帧，与视频切点逐帧重合）
    fps = int(plan["canvas"]["fps"])
    for s in plan["subtitles"]:
        f0 = int(round(float(s["start"]) * fps))
        f1 = max(f0 + 1, int(round(float(s["end"]) * fps)))
        t0_us, t1_us = lib.f2us(f0, fps), lib.f2us(f1, fps)
        font_name = style.get("font", "字语云黑宋")
        font = getattr(FontType, font_name) if font_name else None
        seg = draft.TextSegment(
            s["text"], draft.trange(t0_us, t1_us - t0_us),
            font=font,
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

    lib.write_json(proj / "edit_plan.json", {
        "draft": name, "draft_path": str(draft_dir),
        "canvas": plan["canvas"], "audio": plan["audio_path"],
        "total_s": plan["audio_duration"],
        "rule": "镜头切点=字幕切点；每个镜头的画面内容对应它下面那条口播",
        "shots": [{"order": i + 1, "id": it["shot"]["id"], "clip": f'{it["shot"]["id"]}.mp4',
                   "src": it["shot"]["src"], "src_in_s": it["shot"].get("in_s", 0.0),
                   "timeline_s": [it["start"], it["end"]], "dur_s": it["dur"], "frames": it["frames"],
                   "voiceover": it["shot"].get("voiceover", ""),
                   "picture": it["shot"].get("picture", "")}
                  for i, it in enumerate(tl)],
        "subtitles": plan["subtitles"],
    })
    print(json.dumps({"ok": ver["ok"], "draft": name, "path": str(draft_dir),
                      "total_s": plan["audio_duration"], "shots": len(tl),
                      "subtitles": len(plan["subtitles"]),
                      "promote": rep.as_dict(), "verify_ok": ver["ok"],
                      "style_warnings": warns}, ensure_ascii=False, indent=2))
    return 0 if ver["ok"] else 4


if __name__ == "__main__":
    sys.exit(main())
