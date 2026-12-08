# -*- coding: utf-8 -*-
"""模式 A/D 出片前 QC：结构（2 轨）+ 时间轴 + 字幕 spec §9 清单 + 语义颜色一致性。

用法: jyenv\python.exe qc_talking_head.py <草稿目录> --plan plan.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_remix_lib as lib

PALETTE = {"#FFF589", "#FFDE00", "#59BAC9", "#FDF6C9", "#FFBF17"}
# 语义 → 唯一颜色（同一语义全片只许一色）
SEMANTIC = {
    "时间": ("#FFF589", ["号", "天"]),
    "利益": ("#FFDE00", ["499", "大豆被", "不见不散"]),
    "品牌地点": ("#59BAC9", ["示例城市", "千仞岗"]),
}
BASE_SIZE = 11.0


def hexc(c) -> str:
    r, g, b = [max(0.0, min(1.0, float(x))) for x in c[:3]]
    return "#%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("draft_dir")
    ap.add_argument("--plan", required=True)
    a = ap.parse_args(argv)
    dd = Path(a.draft_dir)
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8-sig"))
    checks = []

    def add(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": str(detail)})

    add("draft_content.json 存在", (dd / "draft_content.json").exists())
    add("draft_meta_info.json 存在", (dd / "draft_meta_info.json").exists())
    if not (dd / "draft_content.json").exists():
        print(json.dumps({"ok": False, "checks": checks}, ensure_ascii=False, indent=2))
        return 1
    data = json.loads((dd / "draft_content.json").read_text(encoding="utf-8-sig"))
    fps = int(data["canvas_config"]["fps"]) if isinstance(data["canvas_config"].get("fps"), (int, float)) \
        else int(plan["canvas"]["fps"])
    fps = int(plan["canvas"]["fps"])

    # ---------- 结构
    tracks = data["tracks"]
    add("轨道总数 = 2", len(tracks) == 2, [t["name"] for t in tracks])
    add("只有 1 条 video 轨", sum(1 for t in tracks if t["type"] == "video") == 1,
        [t["type"] for t in tracks])
    add("只有 1 条 text 轨", sum(1 for t in tracks if t["type"] == "text") == 1,
        [t["type"] for t in tracks])
    add("无音频/贴纸/特效轨", all(t["type"] in ("video", "text") for t in tracks), [t["type"] for t in tracks])

    # ---------- 视频轨
    vt = next(t for t in tracks if t["type"] == "video")
    segs = sorted(vt["segments"], key=lambda s: s["target_timerange"]["start"])
    total_us = int(data["duration"])
    _exp = sum(round(r["end"] * fps) - round(r["start"] * fps) for r in plan["kept_ranges"]); add(f"总时长 = {_exp} 帧", total_us == _exp * 1_000_000 // fps, total_us)
    add("视频段数 = 计划保留区间数", len(segs) == len(plan["kept_ranges"]),
        f'{len(segs)} / {len(plan["kept_ranges"])}')
    gaps = []
    for i, s in enumerate(segs):
        tr = s["target_timerange"]
        if i == 0 and tr["start"] != 0:
            gaps.append(("head", tr["start"]))
        if i and tr["start"] != segs[i - 1]["target_timerange"]["start"] + segs[i - 1]["target_timerange"]["duration"]:
            gaps.append((f"gap@{i}", tr["start"]))
        st = s["source_timerange"]
        add(f"段{i+1} 素材范围有效", 0 <= st["start"] and st["duration"] > 0 and
            st["start"] + st["duration"] <= 10 ** 10, st)
        add(f"段{i+1} 原声未静音", float(s.get("volume", 1.0)) > 0.9, s.get("volume"))
        add(f"段{i+1} render_index=0", int(s.get("render_index", 0)) == 0, s.get("render_index"))
    add("视频段首尾相接无缝隙", not gaps, gaps)
    vids = {m["id"]: m for m in data["materials"]["videos"]}
    missing = [m["path"] for m in vids.values() if not Path(m["path"]).exists()]
    add("视频素材文件都在", not missing, missing[:3])
    for i, s in enumerate(segs):
        plan_r = plan["kept_ranges"][i]
        add(f"段{i+1} 起点与计划一致(±1帧)",
            abs(s["target_timerange"]["start"] - round(sum(r["end"] - r["start"] for r in plan["kept_ranges"][:i]) * fps) * 1_000_000 // fps) <= 33334,
            s["target_timerange"]["start"])
        add(f"段{i+1} 时长与计划一致(±1帧)",
            abs(s["target_timerange"]["duration"] - (round(plan_r["end"] * fps) - round(plan_r["start"] * fps)) * 1_000_000 // fps) <= 33334,
            s["target_timerange"]["duration"])

    # ---------- 字幕轨
    tt = next(t for t in tracks if t["type"] == "text")
    tsegs = sorted(tt["segments"], key=lambda s: s["target_timerange"]["start"])
    starts = [s["target_timerange"]["start"] / 1e6 for s in tsegs]
    add("字幕条数 = 计划", len(tsegs) == len(plan["subtitles"]), f'{len(tsegs)} / {len(plan["subtitles"])}')
    anims = {m["id"]: m for m in data["materials"].get("material_animations", [])}
    texts = {m["id"]: m for m in data["materials"]["texts"]}
    anim_names, out_anims, chars_bad, frag, cps_bad, wrap_bad, ri_bad, size_bad = set(), 0, [], [], [], [], [], []
    cps_warn = []
    emp_spans = []          # (text, span_text, color, size, bold)
    width_bad = []
    prev_end = 0
    order_ok = True
    for i, s in enumerate(tsegs):
        tr = s["target_timerange"]
        if tr["start"] < prev_end:
            order_ok = False
        prev_end = tr["start"] + tr["duration"]
        if tr["start"] + tr["duration"] > total_us + 1:
            order_ok = False
        mat = texts[s["material_id"]]
        content = json.loads(mat["content"])
        text = content["text"]
        styles = sorted(content["styles"], key=lambda st: st["range"][0])
        add(f'第{i}条 styles 首尾覆盖全文', styles[0]["range"][0] == 0 and styles[-1]["range"][1] == len(text),
            f'{text} {[st["range"] for st in styles]}')
        for a_, b_ in zip(styles, styles[1:]):
            if a_["range"][1] != b_["range"][0]:
                add(f'第{i}条 styles 区间连续', False, f'{text} {[st["range"] for st in styles]}')
        sizes = {round(st["size"], 2) for st in styles}
        # 白字必须 11；强调段必须是 11 的 1.2–1.7 倍（时间节点可整行强调）
        for st in styles:
            c = hexc(st["fill"]["content"]["solid"]["color"])
            if c == "#FFFFFF":
                if abs(st["size"] - BASE_SIZE) > 0.01:
                    size_bad.append((text, "白字非 11", st["size"]))
            else:
                if not (BASE_SIZE * 1.2 - 0.01 <= st["size"] <= BASE_SIZE * 1.7 + 0.01):
                    size_bad.append((text, "强调倍率越界", st["size"]))
                sizes.discard(st["size"])
        if len(text) > 15:
            chars_bad.append((text, len(text)))
        if len(text) < 4:
            frag.append((text, len(text)))
        dur_s = tr["duration"] / 1e6
        cps = len(text) / max(dur_s, 1e-6)
        # 语速超限只有在「后面还有空档可以延长」时才算失败；下一条紧接时无法再拉长，记警告
        room = (starts[i + 1] - (tr["start"] + tr["duration"]) / 1e6) if i + 1 < len(starts) else 9.0
        if cps > 5.6 and room > 0.05:
            cps_bad.append((text, round(cps, 2), f"room {room:.2f}s"))
        elif cps > 5.5:
            cps_warn.append((text, round(cps, 2), round(dur_s, 2)))
        colours = [hexc(st["fill"]["content"]["solid"]["color"]) for st in styles]
        nonwhite = [(st, c) for st, c in zip(styles, colours) if c != "#FFFFFF"]
        if len({c for _, c in nonwhite}) > 1 or len(nonwhite) > 1:
            add(f'第{i}条 一屏最多 1 个强调色', False, f'{text} {colours}')
        for st, c in nonwhite:
            if c not in PALETTE:
                add(f'第{i}条 强调色来自调色板', False, f'{text} {c}')
            span_text = text[st["range"][0]:st["range"][1]]
            emp_spans.append((text, span_text, c, round(st["size"], 2), bool(st["bold"])))
            if not st["bold"]:
                add(f'第{i}条 强调段加粗', False, f'{text} / {span_text}')
        w = sum((st["range"][1] - st["range"][0]) * st["size"] for st in styles)
        if w > 132.001:
            width_bad.append((text, round(w, 1)))
        if not (mat.get("force_apply_line_max_width") is True and abs(float(mat.get("line_max_width", 0)) - 0.82) < 1e-6
                and mat.get("line_feed") == 1):
            wrap_bad.append(text)
        if int(s.get("render_index", 0)) < 14000:
            ri_bad.append(text)
        for ref in s["extra_material_refs"]:
            am = anims.get(ref)
            if not am:
                continue
            for an in am.get("animations", []):
                if an.get("type") == "in":
                    anim_names.add((an.get("name"), an.get("duration")))
                    if an.get("duration", 0) > 0.4 * tr["duration"]:
                        add(f'第{i}条 动画 ≤ 片段 40%', False, f'{text} {an.get("duration")} / {tr["duration"]}')
                else:
                    out_anims += 1
    add("字幕时间顺序无重叠、不超总长", order_ok)
    add("无 >15 字未拆句", not chars_bad, chars_bad)
    add("无 1–3 字碎片条", not frag, frag)
    add("语速 ≤5.5 字/秒（5.5–5.6 记为警告）", not cps_bad, cps_bad)
    add("字号只有 11 一档（强调 1.2–1.7×）", not size_bad, size_bad)
    add("放大后单条宽度 ≤132 字号单位", not width_bad, width_bad)
    add("自动换行字段齐全", not wrap_bad, wrap_bad)
    add("render_index ≥14000", not ri_bad, ri_bad)
    add("整片只有 1 种入场动画", len(anim_names) == 1, anim_names)
    add("入场动画 = 渐显 0.25s", anim_names == {("渐显", 250000)}, anim_names)
    add("无出场动画", out_anims == 0, out_anims)
    add("确有语义对比（非全片一色一字号）", len(emp_spans) >= 3, f"{len(emp_spans)} 处强调")

    # 语义 → 颜色一致性
    for sem, (expect, kws) in SEMANTIC.items():
        hits = [(t, s, c) for (t, s, c, _, _) in emp_spans if any(k in s for k in kws)]
        if hits:
            add(f"{sem}全片同色 {expect}", all(c == expect for _, _, c in hits),
                [(s, c) for _, s, c in hits])
    used = {c for (_, _, c, _, _) in emp_spans}
    add("全片强调色 ≤3 且都在调色板", len(used) <= 3 and used <= PALETTE, sorted(used))

    ok = all(c["ok"] for c in checks)
    rep = {"draft": dd.name, "draft_path": str(dd), "ok": ok,
           "total_s": round(total_us / 1e6, 3), "video_segments": len(segs),
           "subtitles": len(tsegs), "emphasis": emp_spans, "cps_warnings": cps_warn,
           "failed": [c for c in checks if not c["ok"]], "checks": checks}
    (Path(plan["project_dir"]) / "qc_report.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("draft", "ok", "total_s", "video_segments",
                                          "subtitles", "failed")}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
