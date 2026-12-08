# -*- coding: utf-8 -*-
"""画面语义签核（semantic gate）：把「这句文案配的这个画面对不对」变成一道可执行的闸门。

为什么需要它
------------
`qc_remix_draft.py` 只证明**时间对齐**（切点=字幕起点、轨道数、样式合规），
它对「这条字幕下面这段画面到底拍的是什么」一无所知。实测翻车案例：
台本说「四楼有家三千平米」，配的画面是**室外夜市服装摊**（有行道树和街灯），
QC 依然 36/36 全绿。所以语义必须单独签核，且不能靠拼图下结论。

用法
----
    # 1) 从**渲染好的 clips** 抽帧 + 生成签核模板
    python scripts\\semantic_qc.py <project_dir>\\cut_plan.json make

    # 2) 人看 work\\semantic\\sheet_*.jpg，把 semantic_qc.json 里每条 verdict 改成 ok
    # 3) 复验（任何一条不是 ok、或环境属性与文案冲突，都 fail）
    python scripts\\semantic_qc.py <project_dir>\\cut_plan.json check

判定项
------
1. 每镜 `verdict` 必须是 `ok`（`TODO` 也算未签核 → fail）；
2. cut_plan 每镜必须写 `env`（indoor/outdoor），且与字幕里的空间词/路径词**不冲突**
   —— 室内外互换是本 skill 最高频、观众一眼能看出的错配，所以做成硬失败；
3. 字幕点名了商品（羽绒服/毛衣/拖鞋…）而画面描述里没有该商品 → warn（要人工确认）；
4. `unmatched` 非空时不算 fail，但**必须写进交付说明**（没对应素材要明说，不许静默凑）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: E402

FFMPEG = _paths.ffmpeg()
FFPROBE = _paths.ffprobe()

# 字幕文本 → 期望的环境属性。只放"一眼能定性"的词，避免误伤。
INDOOR_WORDS = ("店内", "进店", "门店", "四楼", "三楼", "二楼", "楼层", "平米",
                "货架", "展厅", "卖场", "柜台", "收银", "试衣", "室内", "摊位", "通道")
OUTDOOR_WORDS = ("地铁", "站", "街", "路口", "直走", "往南", "往北", "走出去",
                 "门面", "大楼", "招牌", "室外", "广场", "百米", "路上")
# 商品词：字幕点名了商品，画面就该看得见它
PRODUCT_WORDS = ("羽绒服", "白鸭绒", "鸭绒", "羽绒", "棉拖鞋", "拖鞋", "毛衣",
                 "开衫", "针织", "棉服", "大衣", "裤子", "鞋子", "手套", "围巾")


def read_json(path: Path):
    """容错读：cut_plan / semantic_qc 可能被其他工具写成带 BOM 的 UTF-8。"""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def probe_duration(path: Path) -> float:
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def expected_env(text: str) -> str | None:
    """从一句文案推断期望环境；两类词都出现或都没有 → 不判（None）。"""
    has_in = any(w in text for w in INDOOR_WORDS)
    has_out = any(w in text for w in OUTDOOR_WORDS)
    if has_in and not has_out:
        return "indoor"
    if has_out and not has_in:
        return "outdoor"
    return None


def shot_text(plan: dict, shot: dict) -> str:
    subs = plan["subtitles"]
    return "／".join(subs[i]["text"] for i in shot["lines"])


def load_font(size: int):
    from PIL import ImageFont
    for p in (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc",
              r"C:\Windows\Fonts\simhei.ttf"):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def cmd_make(plan_path: Path, at: float, height: int, per_sheet: int) -> int:
    from PIL import Image, ImageDraw

    plan = read_json(plan_path)
    proj = Path(plan["project_dir"])
    work = proj / "work" / "semantic"
    work.mkdir(parents=True, exist_ok=True)
    for old in work.glob("*.jpg"):
        old.unlink()

    W = int(height * 9 / 16)
    rows, frames = [], []
    for i, shot in enumerate(plan["shots"], 1):
        clip = proj / "clips" / f'{shot["id"]}.mp4'
        if not clip.exists():
            print(json.dumps({"ok": False, "error": f"片段不存在，先跑 render_cut：{clip}"},
                             ensure_ascii=False))
            return 2
        t = min(at, max(0.1, probe_duration(clip) * 0.45))
        out = work / f'{i:02d}_{shot["id"]}.jpg'
        subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clip),
                        "-frames:v", "1", "-vf", f"scale={W}:{height}", str(out)], check=True)
        frames.append(out)
        text = shot_text(plan, shot)
        rows.append({
            "order": i, "id": shot["id"], "src": shot["src"], "in_s": shot.get("in_s", 0.0),
            "frame_at_s": round(t, 2), "env": shot.get("env"), "tod": shot.get("tod"),
            "line": text, "picture": shot.get("picture", ""),
            "expected_env": expected_env(text),
            "verdict": "TODO", "note": "",
        })

    font = load_font(24)
    font_small = load_font(20)
    for s in range(0, len(frames), per_sheet):
        chunk = frames[s:s + per_sheet]
        cols = 2
        r = (len(chunk) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * W, r * (height + 62)), (16, 16, 16))
        d = ImageDraw.Draw(sheet)
        for k, f in enumerate(chunk):
            row = rows[s + k]
            x, y = (k % cols) * W, (k // cols) * (height + 62)
            sheet.paste(Image.open(f).convert("RGB"), (x, y))
            d.text((x + 8, y + height + 4), f'#{row["order"]:02d}  {row["id"]}', fill=(255, 210, 60), font=font)
            d.text((x + 8, y + height + 32), f'「{row["line"]}」', fill=(255, 255, 255), font=font_small)
        sheet.save(work / f"sheet_{s // per_sheet + 1}.jpg", quality=90)

    qc = proj / "semantic_qc.json"
    if not qc.exists():  # 已有签核结果时不覆盖，避免丢掉人工结论
        qc.write_text(json.dumps({"plan": str(plan_path), "shots": rows, "unmatched": []},
                                 ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps({"ok": True, "frames": len(frames),
                      "sheets": sorted(p.name for p in work.glob("sheet_*.jpg")),
                      "template": str(qc),
                      "next": "看图把 semantic_qc.json 里每镜 verdict 改成 ok，再跑 check"},
                     ensure_ascii=False, indent=2))
    for row in rows:
        flag = f'  ⚠ 期望 {row["expected_env"]}' if row["expected_env"] and row["env"] != row["expected_env"] else ""
        print(f'#{row["order"]:02d} env={row["env"] or "未标注":<8} 「{row["line"]}」 → {row["picture"][:34]}{flag}')
    return 0


def cmd_check(plan_path: Path) -> int:
    plan = read_json(plan_path)
    proj = Path(plan["project_dir"])
    qc_path = proj / "semantic_qc.json"
    res: dict = {"ok": False, "checks": [], "warns": []}

    def check(name, ok, detail=""):
        res["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    check("semantic_qc.json 存在（先跑 make 并逐镜签核）", qc_path.exists())
    if not qc_path.exists():
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 2
    qc = read_json(qc_path)
    rows = qc.get("shots") or []
    check(f"签核条目数 = 镜头数（{len(plan['shots'])}）", len(rows) == len(plan["shots"]),
          f'{len(rows)} vs {len(plan["shots"])}')

    todo = [r["id"] for r in rows if str(r.get("verdict", "")).lower() != "ok"]
    check("每镜 verdict 均为 ok", not todo, todo)

    missing_env = [s["id"] for s in plan["shots"] if not s.get("env")]
    check("cut_plan 每镜都标注了 env（indoor/outdoor）", not missing_env, missing_env)

    bad_env = [s["id"] for s in plan["shots"] if s.get("env") not in (None, "", "indoor", "outdoor")]
    check("env 取值合法（indoor/outdoor）", not bad_env, bad_env)

    conflicts = []
    for shot in plan["shots"]:
        exp = expected_env(shot_text(plan, shot))
        if exp and shot.get("env") and exp != shot["env"]:
            conflicts.append({"id": shot["id"], "line": shot_text(plan, shot),
                              "env": shot["env"], "expected": exp})
    check("没有「室内/室外」与文案冲突的镜头", not conflicts, conflicts)

    for shot in plan["shots"]:
        text = shot_text(plan, shot)
        hits = [w for w in PRODUCT_WORDS if w in text]
        if hits and not any(w in shot.get("picture", "") for w in hits):
            res["warns"].append({"id": shot["id"], "line": text, "product": hits,
                                 "picture": shot.get("picture", ""),
                                 "hint": "文案点名了商品，但画面描述里没有它 —— 确认画面真能看见这个商品"})

    unmatched = qc.get("unmatched") or []
    if unmatched:
        res["warns"].append({"check": "存在无对应素材的文案", "detail": unmatched,
                             "hint": "允许，但必须在交付说明里点名，不许静默凑画面"})

    res["ok"] = not [c for c in res["checks"] if not c["ok"]]
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="画面语义签核闸门")
    ap.add_argument("plan")
    ap.add_argument("action", choices=["make", "check"])
    ap.add_argument("--at", type=float, default=0.6, help="抽帧时间点（秒），默认 0.6")
    ap.add_argument("--height", type=int, default=960, help="抽帧高度，默认 960（不许太小，看不出室内外）")
    ap.add_argument("--per-sheet", type=int, default=4, help="每张拼图放几格，默认 4")
    a = ap.parse_args(argv)
    plan_path = Path(a.plan)
    if a.action == "make":
        return cmd_make(plan_path, a.at, a.height, a.per_sheet)
    return cmd_check(plan_path)


if __name__ == "__main__":
    sys.exit(main())
