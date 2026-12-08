# -*- coding: utf-8 -*-
"""画面语义闸门的 smoke 测试：不需要 ffmpeg / 剪映 / 任何模型，纯逻辑验证。

用途：**换一台机器部署完后，先跑这个确认闸门没装坏。**
它在临时目录里造一份最小 cut_plan + semantic_qc，跑真实的 cmd_check，覆盖四种情形：

1. 正常签核 → 通过；
2. 有 TODO（没签） → 必须 fail；
3. **室内外与文案冲突**（「四楼有家三千平米」标成 outdoor） → 必须 fail；
4. 修好 env → 又能通过。

用法：
    python setup/smoke/smoke_semantic_gate.py
退出码 0 = 全绿。
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2]
SQ = SKILL / "scripts" / "semantic_qc.py"


def load_module():
    if not SQ.exists():
        raise SystemExit(f"缺少脚本：{SQ}")
    spec = importlib.util.spec_from_file_location("semantic_qc", SQ)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_plan(proj: Path, env_of_shot_a: str, verdict_b: str = "ok") -> Path:
    plan = {
        "audio": "audio.wav", "source_dir": str(proj), "project_dir": str(proj),
        "canvas": {"width": 1080, "height": 1920, "fps": 30},
        "subtitle_style": {"size": 11, "y": -0.34, "line_max_width": 0.82},
        "subtitles": [
            {"start": 0.0, "end": 1.8, "text": "四楼有家三千平米", "emphasis": []},
            {"start": 1.8, "end": 3.2, "text": "广汇羽绒城", "emphasis": []},
        ],
        "shots": [
            {"id": "a", "src": "x.mp4", "in_s": 0.0, "lines": [0], "voiceover": "四楼有家三千平米",
             "picture": "室外夜市服装摊区（故意配错）", "env": env_of_shot_a, "tod": "night"},
            {"id": "b", "src": "y.mp4", "in_s": 0.0, "lines": [1], "voiceover": "广汇羽绒城",
             "picture": "店内羽绒服货架", "env": "indoor", "tod": "day"},
        ],
    }
    p = proj / "cut_plan.json"
    p.write_text(json.dumps(plan, ensure_ascii=False, indent=2), "utf-8")
    qc = {"plan": str(p), "shots": [
        {"id": "a", "verdict": "ok", "note": ""},
        {"id": "b", "verdict": verdict_b, "note": ""},
    ], "unmatched": []}
    (proj / "semantic_qc.json").write_text(json.dumps(qc, ensure_ascii=False, indent=2), "utf-8")
    return p


def run_check(sq, plan: Path) -> tuple[int, dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sq.cmd_check(plan)
    try:
        return rc, json.loads(buf.getvalue())
    except Exception:
        return rc, {}


def main() -> int:
    sq = load_module()
    fails: list[str] = []

    # --- 1) 词表推断（室内外判定的地基）
    cases = [
        ("四楼有家三千平米", "indoor"),
        ("的广汇羽绒城", None),
        ("坐地铁到友谊桥站", "outdoor"),
        ("到八百半往南直走", "outdoor"),
        ("还好逛的地方", None),
        ("广汇羽绒城", None),
        ("一百米直奔这个", "outdoor"),
    ]
    for text, want in cases:
        got = sq.expected_env(text)
        if got != want:
            fails.append(f'expected_env("{text}") = {got!r}，应为 {want!r}')
        else:
            print(f'  ok  expected_env("{text}") -> {got}')

    with tempfile.TemporaryDirectory() as td:
        proj = Path(td)

        # --- 2) 正确配置 → 通过
        plan = make_plan(proj, "indoor")
        rc, out = run_check(sq, plan)
        if not (rc == 0 and out.get("ok")):
            fails.append(f"正确配置应通过，实际 rc={rc} ok={out.get('ok')}")
        else:
            print("  ok  正确配置 → ok:true")

        # --- 3) 有 TODO → 必须 fail
        plan = make_plan(proj, "indoor", verdict_b="TODO")
        rc, out = run_check(sq, plan)
        if rc == 0:
            fails.append("存在 TODO 时 check 应 fail，实际放行了")
        else:
            print("  ok  TODO 未签核 → fail")

        # --- 4) 室内外冲突（真实踩过的「四楼三千平米配室外夜市」）
        plan = make_plan(proj, "outdoor")
        rc, out = run_check(sq, plan)
        conflict = [c for c in out.get("checks", []) if not c["ok"] and "室内/室外" in c["check"]]
        if rc == 0 or not conflict:
            fails.append("室内外冲突未被拦住")
        else:
            print(f"  ok  室内外冲突 → fail：{json.dumps(conflict[0]['detail'], ensure_ascii=False)}")

        # --- 5) 把 env 修对 → 又能通过
        plan = make_plan(proj, "indoor")
        rc, out = run_check(sq, plan)
        if rc != 0:
            fails.append(f"修正 env 后应通过，实际 rc={rc}")
        else:
            print("  ok  修正 env 后 → ok:true")

    if fails:
        print("\n失败：")
        for f in fails:
            print("  ✗", f)
        return 1
    print("\nSEMANTIC GATE SMOKE: all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
