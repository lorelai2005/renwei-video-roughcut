# -*- coding: utf-8 -*-
"""模式 C：按 plan.json 渲成片（硬切拼接 + 可选字幕贴片 + 可选原声）。

用法
----
    python scripts\\crowd_event_cut.py plan.json --out 成片.mp4 --clean 母版.mp4

plan.json（最小形态）

    {
      "canvas": [1080, 1920],
      "fps": 30,
      "audio": "none",              // none | source
      "caption": "cap.png",         // 相对 plan.json 所在目录；空则不烧字幕
      "segments": [
        {"src": "D:/素材/a.mp4", "in": 0.2, "dur": 1.667, "label": "① 人气"},
        {"src": "D:/素材/b.mp4", "in": 12.833, "dur": 1.433, "label": "② 货"}
      ]
    }

硬切、无转场、不变速、无推拉——这是模式 C 的规范，脚本不做任何花活。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crowd_event_lib as lib  # noqa: E402


def build_filter(plan: dict, with_caption: bool) -> tuple[str, str, str | None]:
    """返回 (filter_complex, 视频输出标签, 音频输出标签或 None)。"""
    fps = plan["_fps"]
    W, H = int(plan["canvas"][0]), int(plan["canvas"][1])
    segs = plan["_segments"]
    with_audio = plan["audio"] == "source"
    parts, pairs = [], []
    for i, s in enumerate(segs):
        # 注意：start_frame/end_frame 是**时间轴累计帧号**，不能拿去 trim 单个素材；
        # 素材内要用 in_s 换算出来的帧号。搞混会让每段都比计划晚切（实测差 0.2–0.6s）。
        f0 = int(round(s["in_s"] * fps))
        f1 = f0 + int(s["frames"])
        parts.append(
            f"[{i}:v]fps={fps},trim=start_frame={f0}:end_frame={f1},"
            f"setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,setsar=1,format=yuv420p[v{i}]")
        if not with_audio:
            continue
        if s["probe"]["has_audio"]:
            mv = lib.mean_volume_db(s["src"], s["in_s"], s["dur_s"])
            gain = 0.0 if mv is None else max(-12.0, min(18.0, lib.TARGET_MEAN_DB - mv))
            parts.append(
                f"[{i}:a]atrim=start={s['in_s']:.3f}:duration={s['dur_s']:.3f},"
                f"asetpts=PTS-STARTPTS,volume={gain:.1f}dB,"
                f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a{i}]")
            s["_gain_db"] = round(gain, 1)
        else:
            parts.append(
                f"anullsrc=r=48000:cl=stereo,atrim=duration={s['dur_s']:.3f},"
                f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a{i}]")
            s["_gain_db"] = None
        pairs.append(f"[v{i}][a{i}]")

    if with_audio:
        parts.append("".join(pairs) + f"concat=n={len(segs)}:v=1:a=1[vc][ac]")
        a_out: str | None = "ac"
    else:
        parts.append("".join(f"[v{i}]" for i in range(len(segs))) +
                     f"concat=n={len(segs)}:v=1:a=0[vc]")
        a_out = None

    v_out = "vc"
    if with_caption:
        parts.append(f"[{len(segs)}:v]format=rgba,scale={W}:{H}[cap]")
        parts.append("[vc][cap]overlay=0:0:format=auto:shortest=0[vo]")
        v_out = "vo"
    return ";".join(parts), v_out, a_out


def encode_args(enc: str, qflag: str, crf: int) -> list[str]:
    if enc == "libx264":
        return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf)]
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", str(crf)]
    if enc == "h264_qsv":
        return ["-c:v", "h264_qsv", "-global_quality", str(crf)]
    return ["-c:v", "h264_mf", "-b:v", "10M"]


def render(plan: dict, out: Path, with_caption: bool, audio: bool,
           crf: int, clean: Path | None = None) -> dict:
    ff = lib.ffmpeg()
    segs = plan["_segments"]
    fps = plan["_fps"]
    total_s = plan["_total_s"]
    fc, v_out, a_out = build_filter(plan, with_caption)
    enc, qflag = lib.pick_encoder(ff)
    cmd = [ff, "-hide_banner", "-y"]
    for s in segs:
        cmd += ["-i", s["src"]]
    if with_caption:
        cmd += ["-loop", "1", "-i", str(plan["caption"])]
    cmd += ["-filter_complex", fc, "-map", f"[{v_out}]"]
    if audio:
        cmd += ["-map", f"[{a_out}]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
    else:
        cmd += ["-an"]
    cmd += encode_args(enc, qflag, crf) + \
           ["-pix_fmt", "yuv420p", "-r", str(fps), "-g", str(fps * 2),
            "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-t", f"{total_s:.3f}", "-movflags", "+faststart", str(out)]
    lib.run(cmd)
    made = dict(final=str(out), encoder=enc)

    if clean is not None:
        ccmd = [ff, "-hide_banner", "-y", "-i", str(out), "-map", "0:v", "-c:v", "copy"]
        ccmd += ["-an", "-movflags", "+faststart", str(clean)]
        lib.run(ccmd)
        made["clean"] = str(clean)
    return made


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="人流火爆卡：渲成片")
    ap.add_argument("plan")
    ap.add_argument("--out", required=True)
    ap.add_argument("--clean", default="", help="同时导一条无字幕母版")
    ap.add_argument("--no-caption", action="store_true")
    ap.add_argument("--crf", type=int, default=18)
    args = ap.parse_args(argv)

    plan = lib.load_plan(args.plan)
    warns = lib.check_plan_shape(plan)
    with_cap = bool(plan.get("caption")) and not args.no_caption
    if with_cap and not Path(plan["caption"]).exists():
        print(lib.fmt_report(ok=False, error=f"字幕贴片不存在：{plan['caption']}"))
        return 2
    audio = plan["audio"] == "source"

    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    clean = Path(args.clean).expanduser() if args.clean else None
    made = render(plan, out, with_cap, audio, args.crf, clean)

    for p in [out] + ([clean] if clean else []):
        if not p.exists():
            print(lib.fmt_report(ok=False, error=f"没生成 {p}"))
            return 4

    rep = dict(ok=True, **made,
               canvas=f"{plan['canvas'][0]}x{plan['canvas'][1]}@{plan['_fps']}",
               total_s=plan["_total_s"], frames=plan["_total_frames"],
               audio="source（各段响度对齐 -28dB）" if audio else "none（无音轨）",
               caption=Path(plan["caption"]).name if with_cap else None,
               segments=[dict(order=s["order"], label=s["label"],
                              src=Path(s["src"]).name, in_s=s["in_s"],
                              dur_s=s["dur_s"], frames=s["frames"],
                              start_frame=s["start_frame"],
                              gain_db=s.get("_gain_db")) for s in plan["_segments"]],
               warnings=warns)
    print(lib.fmt_report(**rep))
    (out.parent / "cut_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                                encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
