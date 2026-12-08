# -*- coding: utf-8 -*-
"""字幕排版校验（只读，不改数据）：全正排 + 中缝留白。

用法：
    python validate_variants.py [variants.json]

不传路径时按以下顺序找数据：
    ./variants.json                                   （包内 tools/ 自带副本）
    ../references/crowd-event-caption-variants.json    （安装进 skill 后）
    ./references/crowd-event-caption-variants.json

退出码：0 = 全过；3 = 有问题（逐条打印）
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
# 包内布局：<pkg>/files/tools/ 与 <pkg>/files/scripts/ 平级
# 安装后布局：<skill>/tools/   与 <skill>/scripts/
for cand in (HERE.parent / "scripts", HERE / "scripts", HERE.parent.parent / "scripts"):
    if (cand / "crowd_event_variants.py").exists():
        sys.path.insert(0, str(cand))
        break
import crowd_event_variants as V  # noqa: E402

W, H = 1080, 1920
CT, CB = int(H * 0.33), int(H * 0.66)      # 中缝带：必须 0 墨迹
TOP_MAX = int(H * 0.33)
RIGHT_MAX = int(W * 0.82)


def _default_data() -> Path:
    for c in (HERE / "variants.json",
              HERE.parent / "references" / "crowd-event-caption-variants.json",
              HERE / "references" / "crowd-event-caption-variants.json"):
        if c.exists():
            return c
    return HERE / "variants.json"


def center_ink(v: dict) -> int:
    img = V.render_variant(copy.deepcopy(v), Image.new("RGB", (W, H), (0, 0, 0)))
    a = np.asarray(img.convert("L")) > 18
    return int((a[CT:CB].sum(axis=1) > 3).sum())


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    p = Path(args[0]) if args else _default_data()
    if not p.exists():
        print(f"找不到数据文件：{p}")
        return 2
    vs = json.loads(p.read_text(encoding="utf-8-sig"))
    errs = []
    for v in vs:
        tag = f"{v['id']:02d} {v['name']}"
        for ln in v["lines"]:
            if ln.get("rotate"):
                errs.append(f"{tag}: 有旋转 {ln['txt'][:6]} {ln['rotate']}°（违反 R1）")
            if ln.get("vertical"):
                errs.append(f"{tag}: 有竖排 {ln['txt'][:6]}（违反 R1）")
            bottom = ln["y"] + ln["size"] * 1.05
            if not (bottom <= TOP_MAX or ln["y"] >= CB):
                errs.append(f"{tag}: 压中缝 {ln['txt'][:8]} y={ln['y']}（违反 R2）")
        dirty = center_ink(v)
        if dirty:
            errs.append(f"{tag}: 中缝仍有 {dirty} 行墨迹（违反 R2）")
    print(f"数据：{p}")
    print(f"变体 {len(vs)} 套，问题 {len(errs)} 处")
    for e in errs:
        print("  !", e)
    return 0 if not errs else 3


if __name__ == "__main__":
    raise SystemExit(main())
