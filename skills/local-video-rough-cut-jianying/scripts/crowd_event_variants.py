# -*- coding: utf-8 -*-
"""人流火爆卡 · 15 套字幕效果渲染器（读 references/crowd-event-caption-variants.json），全正排 + 中缝留白

同一段文案、同一张底图，渲染 20 套排版/位置/颜色/字体/字号/行距方案，
输出 out/NN.png（1080×1920）+ 拼图 20宫格 + spec.json / spec.md。
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
F = {
    "sans_black": (r"C:\Windows\Fonts\NotoSansSC-VF.ttf", "Black"),
    "sans_bold": (r"C:\Windows\Fonts\NotoSansSC-VF.ttf", "Bold"),
    "sans_med": (r"C:\Windows\Fonts\NotoSansSC-VF.ttf", "Medium"),
    "serif_black": (r"C:\Windows\Fonts\NotoSerifSC-VF.ttf", "Black"),
    "serif_bold": (r"C:\Windows\Fonts\NotoSerifSC-VF.ttf", "Bold"),
    "yahei": (r"C:\Windows\Fonts\msyhbd.ttc", None),
    "hei": (r"C:\Windows\Fonts\simhei.ttf", None),
    "deng": (r"C:\Windows\Fonts\Dengb.ttf", None),
}
_cache: dict = {}


def font(key: str, size: int):
    k = (key, size)
    if k not in _cache:
        path, weight = F[key]
        f = ImageFont.truetype(path, int(size))
        if weight:
            try:
                f.set_variation_by_name(weight)
            except Exception:
                pass
        _cache[k] = f
    return _cache[k]


def hexc(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def measure(txt, key, size, tracking=0.0):
    f = font(key, size)
    tr = tracking * size
    w = 0
    for ch in txt:
        w += f.getlength(ch) + tr
    w -= tr if txt else 0
    asc, desc = f.getmetrics()
    return w, asc + desc


def draw_text(txt, key, size, tracking, fill, stroke, stroke2, glow, shadow):
    """画到独立图层，返回 (图层, 墨迹bbox)"""
    f = font(key, size)
    tr = tracking * size
    w, h = measure(txt, key, size, tracking)
    sw1 = int(round(stroke["w"])) if stroke else 0
    sw2 = int(round(stroke2["w"])) if stroke2 else 0
    gb = int(glow["blur"] * 2.4) if glow else 0
    sb = int(shadow["blur"] * 2.4 + max(abs(v) for v in shadow["off"])) if shadow else 0
    pad = int(max(sw1, sw2) + gb + sb + 24)
    lw, lh = int(w + pad * 2), int(h + pad * 2)
    layer = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))

    def stamp(color, stroke_w, dy=0, dx=0, mod=None):
        d = ImageDraw.Draw(layer)
        x = pad + dx
        for ch in txt:
            d.text((x, pad + dy), ch, font=f, fill=color,
                   stroke_width=stroke_w, stroke_fill=color if stroke_w else None)
            x += f.getlength(ch) + tr
        return layer

    if shadow:
        tmp = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
        d = ImageDraw.Draw(tmp)
        x = pad
        for ch in txt:
            d.text((x, pad), ch, font=f, fill=hexc(shadow["color"]) + (shadow["alpha"],),
                   stroke_width=sw1 + sw2, stroke_fill=hexc(shadow["color"]) + (shadow["alpha"],))
            x += f.getlength(ch) + tr
        tmp = tmp.filter(ImageFilter.GaussianBlur(shadow["blur"]))
        layer.alpha_composite(tmp, (shadow["off"][0], shadow["off"][1]))

    if glow:
        tmp = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
        d = ImageDraw.Draw(tmp)
        x = pad
        for ch in txt:
            d.text((x, pad), ch, font=f, fill=(0, 0, 0, 0),
                   stroke_width=max(sw1, sw2) + 10, stroke_fill=hexc(glow["color"]) + (255,))
            x += f.getlength(ch) + tr
        tmp = tmp.filter(ImageFilter.GaussianBlur(glow["blur"]))
        layer.alpha_composite(tmp)

    if stroke2:
        stamp(hexc(stroke2["color"]) + (255,), int(stroke2["w"]))
    if stroke:
        stamp(hexc(stroke["color"]) + (255,), int(stroke["w"]))
    if fill:
        if isinstance(fill, (list, tuple)) and len(fill) == 2:
            mask = Image.new("L", (lw, lh), 0)
            d = ImageDraw.Draw(mask)
            x = pad
            for ch in txt:
                d.text((x, pad), ch, font=f, fill=255)
                x += f.getlength(ch) + tr
            top, bot = hexc(fill[0]), hexc(fill[1])
            grad = Image.new("RGBA", (lw, lh))
            gd = ImageDraw.Draw(grad)
            for y in range(lh):
                t = y / max(1, lh - 1)
                gd.line([(0, y), (lw, y)],
                        fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,))
            grad.putalpha(mask)
            layer.alpha_composite(grad)
        else:
            stamp(hexc(fill) + (255,), 0)
    bbox = layer.getbbox() or (0, 0, lw, lh)
    return layer, bbox


def place(canvas, txt, *, size, x, y, anchor="center", key="sans_black",
          tracking=0.0, fill="#FFFFFF", stroke=None, stroke2=None,
          glow=None, shadow=None, rotate=0.0, band=None, vertical=False):
    """x 是 anchor 对应的横向参考点；y 是墨迹顶端"""
    if vertical:
        gap = (tracking * size) if tracking else size * 0.045
        parts = []
        for ch in list(txt):
            l, bb = draw_text(ch, key, size, 0, fill, stroke, stroke2, glow, shadow)
            parts.append((l.crop(bb), bb[2] - bb[0], bb[3] - bb[1]))
        total_h = int(sum(h for _, _, h in parts) + gap * (len(parts) - 1))
        total_w = int(max(w for _, w, _ in parts)) + 40
        layer = Image.new("RGBA", (total_w, total_h + 40), (0, 0, 0, 0))
        cy = 20
        for img, w, h in parts:
            layer.alpha_composite(img, (int((total_w - w) / 2), int(cy)))
            cy += h + gap
        bb = (0, 0, total_w, total_h + 40)
    else:
        layer, bb = draw_text(txt, key, size, tracking, fill, stroke, stroke2, glow, shadow)

    ink_w, ink_h = bb[2] - bb[0], bb[3] - bb[1]
    if rotate:
        layer = layer.rotate(rotate, expand=True, resample=Image.BICUBIC)
        cx, cy = layer.width / 2, layer.height / 2
        # 以墨迹中心为轴：把墨迹中心转到层中心
        mx, my = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
        dx = int(round(cx - mx))
        dy = int(round(cy - my))
        ink_cx, ink_cy = x, y + ink_h / 2
        if band is not None:
            pass
        top_left = (int(ink_cx - cx), int(ink_cy - cy))
        if band is not None:
            _band(canvas, band, ink_cx, ink_cy, layer, rotate)
        canvas.alpha_composite(layer, top_left)
        return
    if band is not None:
        _band(canvas, band, x, y, None, 0, ink_w=ink_w, ink_h=ink_h, anchor=anchor)
    left = {"center": x - ink_w / 2, "left": x, "right": x - ink_w}[anchor]
    canvas.alpha_composite(layer, (int(round(left - bb[0])), int(round(y - bb[1]))))


def _band(canvas, band, x, y, rotated_layer, rotate, ink_w=0, ink_h=0, anchor="center"):
    d = ImageDraw.Draw(canvas)
    col = hexc(band["color"]) + (int(band.get("alpha", 255)),)
    padx, pady = band.get("pad", [26, 14])
    radius = band.get("radius", 12)
    if band.get("span") == "full":
        rect = [-40, y - pady, W + 40, y + ink_h + pady]
    else:
        left = {"center": x - ink_w / 2, "left": x, "right": x - ink_w}[anchor]
        rect = [left - padx, y - pady, left + ink_w + padx, y + ink_h + pady]
    d.rounded_rectangle(rect, radius=radius, fill=col)



# ------------------------------------------------------------------ CLI
DEFAULT_VARIANTS = (Path(__file__).resolve().parent.parent
                    / "references" / "crowd-event-caption-variants.json")


def render_variant(v: dict, bg: Image.Image) -> Image.Image:
    cv = bg.convert("RGBA").copy()
    for b in v.get("band_box", []):
        ImageDraw.Draw(cv).rounded_rectangle(
            b["rect"], radius=b.get("radius", 0),
            fill=hexc(b["color"]) + (int(b.get("alpha", 255)),))
    for ln in v.get("lines", []):
        d = dict(ln)
        place(cv, d.pop("txt"), **d)
    return cv.convert("RGB")


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="人流火爆卡：渲染 15 套字幕效果中的任意几套（全正排、中间留白）")
    ap.add_argument("bg", help="底图（必须是 1080x1920 竖屏截图）")
    ap.add_argument("--variants", default=str(DEFAULT_VARIANTS))
    ap.add_argument("--id", default="", help="只渲指定编号，如 1,3,7；留空=全部")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--sheet", default="", help="另存总览拼图到该路径")
    a = ap.parse_args(argv)

    vs = json.loads(Path(a.variants).read_text(encoding="utf-8"))
    bg = Image.open(a.bg)
    if bg.size != (W, H):
        raise SystemExit(f"底图必须是 {W}x{H}，现在是 {bg.size}")
    want = {int(x) for x in a.id.replace("，", ",").split(",") if x.strip()} if a.id else None
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for v in vs:
        if want and v["id"] not in want:
            continue
        img = render_variant(v, bg)
        p = out / f"{v['id']:02d}_{v['name'].split(' ')[0]}.png"
        img.save(p)
        made.append((v, p))
    print(f"rendered {len(made)} -> {out}")
    for v, p in made:
        print(f"  {v['id']:02d} {v['name']}  [{v['tag']}]  {p.name}")

    if a.sheet and made:
        cols, tw, th, lab = 4, 270, 480, 30
        rows_n = (len(made) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * tw, rows_n * (th + lab)), (10, 10, 10))
        d = ImageDraw.Draw(sheet)
        for i, (v, p) in enumerate(made):
            im = Image.open(p).resize((tw, th))
            x, y = (i % cols) * tw, (i // cols) * (th + lab)
            sheet.paste(im, (x, y))
            d.text((x + 6, y + th + 4), f"{v['id']:02d} {v['name']}",
                   font=font("yahei", 16), fill=(245, 245, 245))
            d.text((x + 6, y + th + 17), v["tag"],
                   font=font("yahei", 13), fill=(150, 150, 158))
        sheet.save(a.sheet, quality=92)
        print("sheet ->", a.sheet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


