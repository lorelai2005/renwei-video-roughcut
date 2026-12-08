# -*- coding: utf-8 -*-
"""模式 C：生成 5 行「人流火爆卡」透明字幕贴片（PNG，画布尺寸）。

用法
----
    python scripts\\crowd_event_caption.py --out cap.png \
        --line "千仞岗&羽绒城" --line "羽绒博览会" --line "11.28 南通开抢" \
        --line "羽绒服69起" --line "尺码数量有限"

    # 也可以用 json 给（键名见 preset：brand/event/when/price/scarcity）
    python scripts\\crowd_event_caption.py --out cap.png --json lines.json

行的顺序 = ①brand ②event ③when ④price ⑤scarcity；行数不足时**从后往前**省略
（规范：①④ 必留，⑤→③→② 依次省）。

输出的 PNG 是 1080x1920 全画布透明图，直接叠在视频上，或放进剪映当贴图。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crowd_event_lib as lib  # noqa: E402

ORDER = ["brand", "event", "when", "price", "scarcity"]


def _font(size: float, path: str, weight: str = "Black"):
    f = ImageFont.truetype(path, int(round(size)))
    if weight:
        try:
            f.set_variation_by_name(weight)
        except Exception:
            pass
    return f


def _masks(txt: str, size: float, stroke_px: float, font_path: str, weight: str):
    f = _font(size, font_path, weight)
    w, h = max(1200, int(size * (len(txt) + 2))), int(size * 3)
    p = Image.new("L", (w, h), 0)
    ImageDraw.Draw(p).text((size, size), txt, font=f, fill=255,
                           stroke_width=int(round(stroke_px)), stroke_fill=255)
    bb = p.getbbox()
    if not bb:
        raise SystemExit(f"文字渲染为空：{txt!r}")
    x0, y0, x1, y1 = bb[0] - 6, bb[1] - 6, bb[2] + 6, bb[3] + 6
    outer = p.crop((x0, y0, x1, y1))
    p2 = Image.new("L", (w, h), 0)
    ImageDraw.Draw(p2).text((size, size), txt, font=f, fill=255)
    inner = p2.crop((x0, y0, x1, y1))
    return outer, inner


def _fit_size(txt: str, ink_h: float, stroke_px: float, font_path: str, weight: str) -> float:
    """让「含描边的墨迹高度」等于预设的 ink_h"""
    size = ink_h / 0.95
    for _ in range(6):
        o, _ = _masks(txt, size, stroke_px * (size / (ink_h / 0.95)), font_path, weight)
        hh = o.getbbox()[3] - o.getbbox()[1]
        if abs(hh - ink_h) <= 2:
            break
        size *= ink_h / max(1, hh)
    return size


def _tint(mask: Image.Image, color: tuple[int, int, int, int]) -> Image.Image:
    img = Image.new("RGBA", mask.size, color[:3] + (0,))
    img.putalpha(mask.point(lambda v: int(v * color[3] / 255)))
    return img


def _grad(mask: Image.Image, top: str, bot: str) -> Image.Image:
    t, b = lib.hex_rgb(top), lib.hex_rgb(bot)
    w, h = mask.size
    g = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(g)
    for y in range(h):
        k = y / max(1, h - 1)
        d.line([(0, y), (w, y)],
               fill=tuple(int(t[i] + (b[i] - t[i]) * k) for i in range(3)) + (255,))
    g.putalpha(mask)
    return g


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成人流火爆卡 5 行字幕贴片")
    ap.add_argument("--out", required=True)
    ap.add_argument("--line", action="append", default=[], help="按 ①…⑤ 顺序给，可重复")
    ap.add_argument("--json", help='{"brand":"…","event":"…","when":"…","price":"…","scarcity":"…"}')
    ap.add_argument("--preset")
    ap.add_argument("--font")
    ap.add_argument("--canvas", default="", help="覆盖画布，如 1080x1920")
    args = ap.parse_args(argv)

    preset = lib.load_preset(args.preset)
    if args.canvas:
        w, h = (int(x) for x in args.canvas.lower().split("x"))
    else:
        w, h = int(preset["canvas"]["width"]), int(preset["canvas"]["height"])

    texts: dict[str, str] = {}
    if args.json:
        raw = json.loads(Path(args.json).read_text(encoding="utf-8-sig"))
        texts = {k: str(v) for k, v in raw.items() if k in ORDER and v}
    for key, txt in zip(ORDER, args.line):
        texts[key] = txt.strip()
    if not texts:
        print(lib.fmt_report(ok=False, error="没有文案：用 --line 或 --json 给"))
        return 2
    if "brand" not in texts or "price" not in texts:
        print(lib.fmt_report(ok=False,
                             error="①brand 与 ④price 必填（没有价格这条片子不成立）",
                             given=texts))
        return 2

    font_path = lib.font_path(args.font)
    weight = preset.get("font_weight", "Black")
    cx = float(preset.get("center_x", w / 2))
    rows = []
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    for slot in preset["slots"]:
        key = slot["key"]
        if key not in texts:
            continue
        txt = texts[key]
        stroke_w = float(slot["stroke"]["width_px"])
        size = _fit_size(txt, float(slot["ink_h"]), stroke_w, font_path, weight)
        outer, inner = _masks(txt, size, stroke_w * (size / (slot["ink_h"] / 0.95)),
                             font_path, weight)
        ob = outer.getbbox()
        outer, inner = outer.crop(ob), inner.crop(ob)
        tw, th = outer.size
        x = int(round(cx - tw / 2))
        y = int(round(float(slot["y"])))
        pad = 70
        mask = Image.new("L", (tw + pad * 2, th + pad * 2), 0)
        mask.paste(outer, (pad, pad))

        sh = slot.get("shadow")
        if sh:
            col = lib.hex_rgb(sh["color"]) + (int(sh["alpha"]),)
            canvas.alpha_composite(
                _tint(mask.filter(ImageFilter.GaussianBlur(sh["blur"])), col),
                (x - pad + int(sh["offset"][0]), y - pad + int(sh["offset"][1])))
        gl = slot.get("glow")
        if gl:
            canvas.alpha_composite(
                _tint(mask.filter(ImageFilter.GaussianBlur(gl["blur"])),
                      lib.hex_rgb(gl["color"]) + (255,)),
                (x - pad, y - pad))
        canvas.alpha_composite(_tint(outer, lib.hex_rgb(slot["stroke"]["color"]) + (255,)), (x, y))
        if slot.get("gradient"):
            canvas.alpha_composite(_grad(inner, *slot["gradient"]), (x, y))
        else:
            canvas.alpha_composite(_tint(inner, lib.hex_rgb(slot["fill"]) + (255,)), (x, y))

        rows.append(dict(slot=key, label=slot["label"], text=txt, font_px=round(size, 1),
                         x=x, y=y, w=tw, h=th,
                         x_pct=[round(x / w * 100, 1), round((x + tw) / w * 100, 1)],
                         y_pct=round(y / h * 100, 1)))

    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)

    # ---- 安全区校验 ----
    sa = preset.get("safe_area", {})
    right_max = float(sa.get("right_max_pct", 0.82)) * w
    bottom_max = float(sa.get("bottom_max_pct", 0.88)) * h
    errors, warns = [], []
    for r in rows:
        if r["x"] + r["w"] > right_max:
            errors.append(f"{r['slot']} 右边界 {r['x_pct'][1]}% 超过 {right_max / w * 100:.0f}%"
                          f"（{r['text']}）→ 改短文案，别压字号")
        if r["y"] + r["h"] > bottom_max:
            errors.append(f"{r['slot']} 底边 {round((r['y'] + r['h']) / h * 100, 1)}% 低于 "
                          f"{bottom_max / h * 100:.0f}%（{r['text']}）")
    missing = [k for k in ORDER if k not in texts]
    if missing:
        warns.append(f"省略了 {missing}（规范允许：⑤→③→② 依次省，①④ 必留）")

    rep = dict(ok=not errors, out=str(out), canvas=f"{w}x{h}", font=Path(font_path).name,
               slots=rows, warnings=warns, errors=errors)
    print(lib.fmt_report(**rep))
    (out.with_suffix(".json")).write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    return 0 if not errors else 3


if __name__ == "__main__":
    sys.exit(main())
