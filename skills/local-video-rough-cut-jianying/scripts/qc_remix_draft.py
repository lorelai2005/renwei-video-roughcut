# -*- coding: utf-8 -*-
"""音频二创混剪草稿的出片前 QC：轨道结构 / 时间轴 / 音画对齐 / 字幕 spec §9。

用法
----
    python scripts\\qc_remix_draft.py "E:\\草稿\\JianyingPro Drafts\\<草稿名>"
    python scripts\\qc_remix_draft.py "<草稿目录>" --plan proj\\cut_plan.json   # 追加与计划的一致性对账

输出一份 JSON：`ok` 是总判定，`checks` 逐项，`shot_map` 是「镜头 ↔ 字幕」对位表（交付说明直接引用）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_remix_lib as lib  # noqa: E402

SEC = 1_000_000
PALETTE = lib.PALETTE


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="音频二创混剪草稿 QC")
    ap.add_argument("draft_dir")
    ap.add_argument("--plan", default="", help="可选：cut_plan.json，用于核对片段与计划一致")
    ap.add_argument("--out", default="", help="可选：把报告写成 json")
    args = ap.parse_args(argv)

    draft_dir = Path(args.draft_dir)
    dc = draft_dir / "draft_content.json"
    res: dict = {"draft": str(draft_dir), "checks": [], "warns": []}

    def check(name, ok, detail=""):
        res["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    check("draft_content.json 存在", dc.exists())
    check("draft_meta_info.json 存在", (draft_dir / "draft_meta_info.json").exists())
    if not dc.exists():
        res["ok"] = False
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 2
    raw = dc.read_text(encoding="utf-8-sig").lstrip()
    if not raw.startswith("{"):
        res["ok"] = False
        res["error"] = "draft_content.json 是密文（剪映打开过），只能重新生成草稿再 QC"
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 2
    data = json.loads(raw)
    tracks = data["tracks"]
    by_type: dict[str, list] = {}
    for t in tracks:
        by_type.setdefault(t["type"], []).append(t)

    check("轨道总数=3（视频+音频+字幕）", len(tracks) == 3, f"{len(tracks)} 条")
    check("视频轨 1 条", len(by_type.get("video", [])) == 1)
    check("音频轨 1 条", len(by_type.get("audio", [])) == 1)
    check("文本轨 1 条", len(by_type.get("text", [])) == 1)
    check("无贴纸/特效/滤镜/第二条视频轨", not any(k in by_type for k in ("sticker", "effect", "filter")))

    vsegs = by_type["video"][0]["segments"]
    asegs = by_type["audio"][0]["segments"]
    tsegs = by_type["text"][0]["segments"]
    starts = [s["target_timerange"]["start"] for s in vsegs]
    durs = [s["target_timerange"]["duration"] for s in vsegs]

    check(f"视频片段 {len(vsegs)} 段", 4 <= len(vsegs) <= 30, str(len(vsegs)))
    check("视频片段首尾相接无缝隙无重叠",
          all(starts[i + 1] == starts[i] + durs[i] for i in range(len(vsegs) - 1)))
    check("每段时长 0.8-6s", all(0.8 * SEC <= d <= 6.0 * SEC for d in durs),
          [round(d / SEC, 3) for d in durs])
    check("视频片段原声已静音", all(abs(s.get("volume", 1.0)) < 1e-6 for s in vsegs))

    check("音频片段 1 条", len(asegs) == 1, str(len(asegs)))
    if asegs:
        a = asegs[0]
        audio_dur = a["target_timerange"]["duration"] / SEC
        check("音频从 0 开始且覆盖整片",
              abs(a["target_timerange"]["start"]) < 1000 and abs(audio_dur - (starts[-1] + durs[-1]) / SEC) < 0.05,
              f"{audio_dur:.2f}s")

    vids = {v["id"]: v for v in data["materials"]["videos"]}
    used = [vids[s["material_id"]]["path"] for s in vsegs]
    check("视频素材文件都存在", all(Path(p).exists() for p in used))
    check("每段素材互不重复", len(set(used)) == len(used))

    # ---------------- 字幕
    texts = {t["id"]: t for t in data["materials"]["texts"]}
    sub_starts = [s["target_timerange"]["start"] / SEC for s in tsegs]
    rows = []
    for s in tsegs:
        mat = texts[s["material_id"]]
        content = json.loads(mat["content"])
        text = content["text"]
        st = s["target_timerange"]["start"] / SEC
        du = s["target_timerange"]["duration"] / SEC
        emph = [(lib.rgb_to_hex(x["fill"]["content"]["solid"]["color"]), x["size"], x["bold"], x["range"])
                for x in content["styles"]
                if lib.rgb_to_hex(x["fill"]["content"]["solid"]["color"]) != "#FFFFFF"]
        rows.append({"text": text, "chars": len(text), "start": round(st, 3), "dur": round(du, 3),
                     "cps": round(len(text) / du, 2) if du else 99,
                     "sizes": [x["size"] for x in content["styles"]],
                     "emphasis": emph, "render_index": s.get("render_index"),
                     "wrap": (mat.get("force_apply_line_max_width"), mat.get("line_max_width"),
                              mat.get("line_feed")),
                     "styles": [(x["range"][0], x["range"][1], x["size"]) for x in content["styles"]]})

    check("无 >15 字未拆句", not [r for r in rows if r["chars"] > 15], [r["text"] for r in rows if r["chars"] > 15])
    check("无 1-3 字碎片", not [r for r in rows if r["chars"] < 4], [r["text"] for r in rows if r["chars"] < 4])
    check("语速 ≤5.5 字/秒", not [r for r in rows if r["cps"] > 5.5], [(r["text"], r["cps"]) for r in rows if r["cps"] > 5.5])
    check("单条时长 ≥0.8s", not [r for r in rows if r["dur"] < 0.8])
    if [r for r in rows if r["dur"] > 1.9]:
        res["warns"].append({"check": "部分字幕 >1.8s（长句需要）", "detail": [(r["text"], r["dur"]) for r in rows if r["dur"] > 1.9]})
    check("每条最多 1 个强调色", not [r for r in rows if len({e[0] for e in r["emphasis"]}) > 1])
    check("强调色来自 spec 调色板", not [e for r in rows for e in r["emphasis"] if e[0].upper() not in PALETTE])
    check("确有语义对比（非全片一字号一颜色）", len([r for r in rows if r["emphasis"]]) >= 2,
          f'{len([r for r in rows if r["emphasis"]])} 条强调')
    check("强调段加粗", all(e[2] for r in rows for e in r["emphasis"]))
    check("放大倍率 1.2-1.7×（编号 3× 除外）",
          all(1.2 <= e[1] / 11.0 <= 1.71 for r in rows for e in r["emphasis"]),
          [(r["text"], e[1]) for r in rows for e in r["emphasis"]])
    check("放大后单条宽度 ≤132 字号单位",
          all(lib.style_width_units([{"range": [a, b], "size": sz} for (a, b, sz) in r["styles"]]) <= 132
              for r in rows))
    check("line_feed=1 / force_apply_line_max_width=true / line_max_width=0.82",
          all(r["wrap"][0] is True and abs((r["wrap"][1] or 0) - 0.82) < 1e-6 and r["wrap"][2] == 1 for r in rows))
    check("render_index ≥14000", all((r["render_index"] or 0) >= 14000 for r in rows))

    anims = data["materials"].get("material_animations", [])
    anim_rows = [(i.get("name"), i.get("type"), i.get("duration")) for a in anims for i in a.get("animations", [])]
    names = {n for (n, _t, _d) in anim_rows}
    check("全片只有 1 种入场动画", len(names) == 1, sorted(names))
    check("入场动画 = 渐显", names == {"渐显"}, sorted(names))
    check("无出场动画", all(t != "out" for (_n, t, _d) in anim_rows))
    check("动画时长 = 250ms", all(abs(d - 250000) < 1000 for (_n, _t, d) in anim_rows))
    limit = []
    for s, r in zip(tsegs, rows):
        for a in anims:
            if a.get("id") in (s.get("extra_material_refs") or []):
                limit += [i["duration"] / SEC <= r["dur"] * 0.4 + 1e-9 for i in a.get("animations", [])]
    check("动画时长 ≤ 片段时长 40%", all(limit), f"{sum(limit)}/{len(limit)}")

    # ---------------- 音画对位
    offs = []
    for st in starts:
        t = st / SEC
        offs.append(round(t - min(sub_starts, key=lambda x: abs(x - t)), 3))
    check("每个镜头切点都对齐到某条字幕起点（±1 帧）", all(abs(o) <= 0.034 for o in offs), offs)

    shot_map = []
    for i, s in enumerate(vsegs):
        a = s["target_timerange"]["start"] / SEC
        b = a + s["target_timerange"]["duration"] / SEC
        subs = [r["text"] for r in rows if r["start"] < b - 0.05 and (r["start"] + r["dur"]) > a + 0.05]
        shot_map.append({"order": i + 1, "clip": Path(vids[s["material_id"]]["path"]).name,
                         "range": [round(a, 3), round(b, 3)], "dur": round(b - a, 3), "subs": subs})
    check("每个镜头都有对应字幕（无空镜无字幕段）", all(m["subs"] for m in shot_map),
          [(m["order"], m["range"]) for m in shot_map if not m["subs"]])

    if args.plan:
        plan = lib.load_plan(args.plan)
        tl = lib.timeline(plan)
        check("片段数与 cut_plan 一致", len(tl) == len(vsegs), f"{len(tl)} vs {len(vsegs)}")
        diffs = [abs(it["start"] - starts[i] / SEC) for i, it in enumerate(tl)]
        check("片段位置与 cut_plan 一致（±1 帧）", all(d <= 0.034 for d in diffs),
              [round(d, 3) for d in diffs])

    res["shot_map"] = shot_map
    res["subtitles"] = rows
    res["ok"] = not [c for c in res["checks"] if not c["ok"]]
    if args.out:
        lib.write_json(args.out, res)
    print(json.dumps({k: v for k, v in res.items() if k != "subtitles"}, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
