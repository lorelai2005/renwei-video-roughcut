# -*- coding: utf-8 -*-
"""模式 C：按 plan.json 生成剪映草稿（视频轨 N 段 + 字幕贴图轨 1 段）。

用法
----
    python scripts\\crowd_event_draft.py plan.json --name "南通羽绒城_活动火爆_01"

结构固定为 2 条轨：

    视频轨「视频」     : N 段原始素材，按 plan 的 in/dur 切，首尾相接，volume=0
    视频轨「字幕贴图」 : 贴片 PNG（type=photo），覆盖 0 → 总长

不建文本轨——字幕是一整块贴片，做成文本轨就无法保留描边+发光的复合样式。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import pyJianYingDraft as draft
from pyJianYingDraft import (ClipSettings, TrackSpec, TrackType, VideoMaterial,
                             VideoSegment, trange)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crowd_event_lib as lib  # noqa: E402


def unique_name(root: Path, base: str) -> str:
    if not (root / base).exists():
        return base
    stem, _, tail = base.rpartition("_")
    n, prefix = (int(tail), stem) if tail.isdigit() and stem else (0, base)
    while True:
        n += 1
        cand = f"{prefix}_{n:02d}"
        if not (root / cand).exists():
            return cand


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="人流火爆卡：生成剪映草稿")
    ap.add_argument("plan")
    ap.add_argument("--name", default="")
    ap.add_argument("--root", default="")
    ap.add_argument("--keep-audio", action="store_true",
                    help="视频段保留原声（默认 volume=0）")
    args = ap.parse_args(argv)

    plan = lib.load_plan(args.plan)
    root = Path(args.root) if args.root else Path(lib._paths.draft_root())
    root.mkdir(parents=True, exist_ok=True)
    base = args.name or (Path(args.plan).resolve().parent.name + "_人流卡")
    name = unique_name(root, base)
    target = root / name
    if (target / ".locked").exists():
        print(lib.fmt_report(ok=False, error=f"草稿被剪映占用：{target}"))
        return 2

    W, H, fps = int(plan["canvas"][0]), int(plan["canvas"][1]), plan["_fps"]
    script = draft.DraftFolder(str(root)).create_draft(name, W, H, fps, allow_replace=False)
    tracks = [TrackSpec(TrackType.video, "视频")]
    cap_name = Path(plan["caption"]).name if plan.get("caption") else ""
    if cap_name:
        tracks.append(TrackSpec(TrackType.video, "字幕贴图"))
    refs = script.append_tracks(tracks)
    v_ref = refs[0]

    vol = 1.0 if args.keep_audio else 0.0
    for s in plan["_segments"]:
        mat = VideoMaterial(s["src"])
        # 帧→µs 必须用「累计帧号」两端相减：f2us 是向下取整，
        # f2us(a)+f2us(b) 会比 f2us(a+b) 少 1µs，剪映里就是一条 1µs 的缝。
        t0 = lib.f2us(s["start_frame"], fps)
        t1 = lib.f2us(s["end_frame"], fps)
        script.add_segment(VideoSegment(
            mat, trange(t0, t1 - t0),
            source_timerange=trange(lib.f2us(int(round(s["in_s"] * fps)), fps), t1 - t0),
            volume=vol, clip_settings=ClipSettings()), v_ref)

    cap_copy = None
    if cap_name:
        cap_src = Path(plan["caption"])
        if not cap_src.exists():
            print(lib.fmt_report(ok=False, error=f"贴片不存在：{cap_src}"))
            return 2
        img = VideoMaterial(str(cap_src))
        script.add_segment(VideoSegment(
            img, trange(0, lib.f2us(plan["_total_frames"], fps)),
            clip_settings=ClipSettings()), refs[1])

    script.save()

    # ---- 后处理：图片素材必须是 photo；贴图轨压在视频轨上面 ----
    dc = target / "draft_content.json"
    data = json.loads(dc.read_text(encoding="utf-8"))
    if cap_name:
        cap_copy = target / cap_name
        shutil.copy2(plan["caption"], cap_copy)
        for m in data["materials"]["videos"]:
            if (m.get("path") or "").lower().endswith((".png", ".jpg", ".jpeg")):
                m["type"] = "photo"
                m["duration"] = lib.f2us(plan["_total_frames"], fps)
                m["has_audio"] = False
                m["path"] = str(cap_copy)
                m["material_name"] = cap_name
    for tr in data["tracks"]:
        is_cap = tr.get("name") == "字幕贴图"
        for seg in tr.get("segments", []):
            seg["render_index"] = 2 if is_cap else 0
            seg["track_render_index"] = 0
    dc.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    # ---- 自查 ----
    data = json.loads(dc.read_text(encoding="utf-8"))
    vseg = data["tracks"][0]["segments"]
    contiguous = all(
        int(vseg[i + 1]["target_timerange"]["start"]) ==
        int(vseg[i]["target_timerange"]["start"]) + int(vseg[i]["target_timerange"]["duration"])
        for i in range(len(vseg) - 1))
    rep = dict(ok=True, draft=name, path=str(target),
               canvas=f"{W}x{H}@{fps}", total_s=plan["_total_s"],
               tracks=[(t["name"], t["type"], len(t["segments"])) for t in data["tracks"]],
               video_segments=len(vseg), contiguous=contiguous,
               overlay=str(cap_copy) if cap_copy else None,
               volume=vol,
               segments=[dict(order=s["order"], label=s["label"],
                              src=Path(s["src"]).name, in_s=s["in_s"],
                              dur_s=s["dur_s"], frames=s["frames"]) for s in plan["_segments"]])
    print(lib.fmt_report(**rep))
    (Path(args.plan).resolve().parent / "draft_report.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
