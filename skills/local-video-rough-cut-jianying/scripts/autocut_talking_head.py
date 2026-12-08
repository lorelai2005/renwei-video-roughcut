# -*- coding: utf-8 -*-
"""一镜到底口播自剪：不需要台本，直接按「声音本身有没有问题」删气口/咳嗽/嗯啊/卡壳/停顿/口水音/摄影口令，
输出可直接建草稿的 plan.json（保留区间 + 重映射后的字幕）。

为什么不需要台本：一镜到底成片里要删的东西几乎都不是"台本没写"，而是**声音本身有毛病**——
咳嗽、清嗓、口水音、嗯啊、卡壳、摄影师的"开始/再来一条"、以及等太久的停顿。这些全部能从
音频（10ms 包络 + 频谱形态）和 ASR 词级时间认出来，所以既不需要台本，也不需要逐帧看画面。

用法（**必须用 asrenv**，要跑 faster-whisper）：
    & "<asrenv python.exe>" scripts\\autocut_talking_head.py "<视频>" -o "<proj>\\plan.json" ^
        --project-dir "<proj>" [--max-pause 0.32] [--lead 0.05] [--tail 0.06] [--all-takes]

产物：
    plan.json      —— 保留区间 + 字幕（喂 build_talking_head_draft.py）
    autocut.json   —— 每个事件的类型/区间/处置/理由/置信度（审计 + 交付说明依据）

判定口径（详见 references/talking-head-autocut.md）：
    S0 整遍重复：开头连续 6 个词重复出现 ≥2 次 → 只留最后一遍（SKILL.md「永远用最后一遍」）
    S1 词地址清洗：ASR 词里如果有 ≥0.25s 的内部静音（模型把咳嗽/停顿并进了一个词），
                   按静音把词拆开、文字只留最后一截 —— 否则"咳嗽"会被词覆盖而漏检
    S2 孤立短块：<0.7s 的能量块、一侧有 ≥0.20s 静音、且不被任何词覆盖 → 咳嗽/清嗓/口水音/嗯啊 → 剪
    S3 句尾边角：块尾/块头有 ≥0.15s 不被词覆盖、又紧邻 ≥0.25s 停顿 → 同样是杂音 → 剪
    S4 停顿：≥ --min-cut-pause 的停顿只在开头保留 max_pause（默认 0.32s）作换气，其余全剪
    S5 语气词：ASR 文本是 嗯/啊/呃/哦/唉/哎/额/唔，且前后都有 ≥0.05s 缝（音频上独立）→ 剪
    S6 卡壳：同一词 1.2s 内重复、前一次更短 → 剪前一次到重说之间
    S7 摄影口令：严格口令表 + 与前后语音至少一侧隔 ≥0.4s → 剪；有歧义的只标记
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FFMPEG = r"E:\auto_cut\tools\ffmpeg\ffmpeg.exe"
FFPROBE = r"E:\auto_cut\tools\ffmpeg\ffprobe.exe"
MODEL = r"E:\auto_cut\tools\models\faster-whisper-large-v3-turbo"

FRAME, HOP = 0.02, 0.01
PUNCT = "，。！？、,.!? "

FILLERS = {"嗯", "啊", "呃", "哦", "唉", "哎", "额", "唔", "噢"}
DIRECTOR_WORDS = {"开始", "准备", "再来", "重来", "停", "停下", "咔", "action", "ok", "okay",
                  "好了", "可以了", "等一下", "别动", "看镜头", "走", "继续"}
EMPH_TIME = re.compile(r"(\d{1,2}\s*月|\d{1,2}\s*[号日]|\d{1,2}\s*点|今天|明天|后天|周末|"
                       r"三天|两天|一天|活动期间|截止|最后)")
EMPH_PRICE = re.compile(r"(\d+(\.\d+)?\s*(元|块|折|起|%|万|千)|满\s*\d+|(?<!\d)\d{2,4}(?!\d)|免费|限时|限量|买一送一|半价|特价)")
PALETTE = {"time": "#FFF589", "price": "#FFDE00", "brand": "#59BAC9"}


# --------------------------------------------------------------------------- 基础
def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"命令失败：{Path(cmd[0]).name} … {r.stderr[-400:]}")


def probe(path: Path) -> dict:
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,width,height,r_frame_rate:stream_side_data=rotation",
                        "-of", "json", str(path)], capture_output=True, text=True)
    o = json.loads(r.stdout or "{}")
    v = next((s for s in o.get("streams", []) if s["codec_type"] == "video"), {})
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    for sd in v.get("side_data_list") or []:
        if float(sd.get("rotation") or 0) in (90.0, 270.0, -90.0):
            w, h = h, w
    num, den = (v.get("r_frame_rate") or "30/1").split("/")
    fps = round(float(num) / float(den or 1), 3) or 30
    return {"duration": float(o.get("format", {}).get("duration") or 0),
            "width": w, "height": h, "fps": fps,
            "has_audio": any(s["codec_type"] == "audio" for s in o.get("streams", []))}


def to_wav(src: Path, out: Path) -> None:
    run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
         "-acodec", "pcm_s16le", str(out)])


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


# --------------------------------------------------------------------------- 声学分析
@dataclass
class Frame:
    db: float
    flat: float
    pitch: float
    low: float
    mid: float
    high: float


def analyse(x: np.ndarray, sr: int) -> list[Frame]:
    hop, win = int(sr * HOP), int(sr * FRAME)
    hann = np.hanning(win)
    out: list[Frame] = []
    for i in range(0, len(x) - win, hop):
        seg = x[i:i + win]
        rms = 20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-12)
        spec = np.abs(np.fft.rfft(seg * hann)) + 1e-12
        power = spec ** 2
        flat = float(np.exp(np.mean(np.log(spec))) / np.mean(spec))
        freqs = np.fft.rfftfreq(win, 1 / sr)
        tot = power.sum() + 1e-12
        low = float(power[freqs < 500].sum() / tot)
        mid = float(power[(freqs >= 500) & (freqs < 4000)].sum() / tot)
        high = float(power[freqs >= 4000].sum() / tot)
        s = seg - seg.mean()
        ac = np.correlate(s, s, "full")[len(s) - 1:]
        ac = ac / (ac[0] + 1e-12)
        lo_lag, hi_lag = int(sr / 400), int(sr / 60)
        pitch = float(ac[lo_lag:hi_lag].max()) if hi_lag > lo_lag else 0.0
        out.append(Frame(rms, flat, pitch, low, mid, high))
    return out


def runs(mask: list[bool], min_len: int = 1) -> list[tuple[int, int]]:
    out, start = [], None
    for i, f in enumerate(mask):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if i - start >= min_len:
                out.append((start, i))
            start = None
    if start is not None and len(mask) - start >= min_len:
        out.append((start, len(mask)))
    return out


def classify(fr: list[Frame]) -> tuple[str, str, str]:
    dur = len(fr) * HOP
    flat = float(np.mean([f.flat for f in fr]))
    pitch = float(np.mean([f.pitch for f in fr]))
    high = float(np.mean([f.high for f in fr]))
    mid = float(np.mean([f.mid for f in fr]))
    low = float(np.mean([f.low for f in fr]))
    if dur <= 0.07 and high > 0.45 and flat > 0.45:
        return "口水音/唇齿杂音", f"{dur * 1000:.0f}ms、高频占比 {high:.0%}、扁平 {flat:.2f}", "high"
    if flat > 0.5 and pitch < 0.3:
        return "咳嗽/清嗓", f"{dur:.2f}s、宽带噪声（扁平 {flat:.2f}、周期性 {pitch:.2f}）", "high"
    if mid > 0.6 and pitch < 0.35:
        return "咳嗽/清嗓", f"{dur:.2f}s、中频宽带（mid {mid:.0%}、周期性 {pitch:.2f}）", "medium"
    if low > 0.55 and pitch < 0.4:
        return "气口/呼吸声", f"{dur:.2f}s、低频为主（low {low:.0%}）", "medium"
    if pitch >= 0.35:
        return "非词汇发声（嗯/啊/清嗓）", f"{dur:.2f}s、有周期性（{pitch:.2f}）但不对应任何词", "medium"
    return "非语音杂音", f"{dur:.2f}s、形态无法归类", "low"


# --------------------------------------------------------------------------- ASR
def transcribe(x: np.ndarray) -> tuple[list[dict], list[dict]]:
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL, device="cpu", compute_type="int8")
    segs, _ = model.transcribe(
        x, language="zh", vad_filter=False, word_timestamps=True,
        condition_on_previous_text=False,
        initial_prompt="以下是普通话的句子，包含嗯、啊、呃这类语气词。")
    words, sinfo = [], []
    for s in segs:
        for w in (s.words or []):
            ww = w.word.strip()
            if ww:
                words.append({"w": ww, "start": float(w.start), "end": float(w.end)})
        if s.text.strip():
            sinfo.append({"start": float(s.start), "end": float(s.end), "text": s.text.strip()})
    return words, sinfo


def split_words_at_gaps(words: list[dict], active: list[bool], min_gap: float = 0.25) -> list[dict]:
    """S1：ASR 有时会把「咳嗽 + 停顿 + 下一个字」并进一个词（实测「线」被拉长到 0.88s）。
    这里按词内部的静音把词拆开，文字只留在最后一截（真实发音），前面几截变成空文本，
    于是它们不再"覆盖"那段咳嗽，后续 S2/S3 才能把它当杂音剪掉。
    """
    out: list[dict] = []
    for wd in words:
        s, e = wd["start"], wd["end"]
        i0, i1 = int(s / HOP), int(e / HOP)
        inner_quiet = [not active[i] for i in range(max(0, i0), min(len(active), i1))]
        gaps = [(a + i0, b + i0) for a, b in runs(inner_quiet, min_len=int(min_gap / HOP))]
        cuts = [(a * HOP, b * HOP) for a, b in gaps]
        if not cuts:
            out.append(dict(wd))
            continue
        parts, cur = [], s
        for (gs, ge) in cuts:
            if gs - cur >= 0.04:
                parts.append((cur, gs))
            cur = ge
        if e - cur >= 0.04:
            parts.append((cur, e))
        if not parts:
            out.append(dict(wd))
            continue
        for idx, (ps, pe) in enumerate(parts):
            out.append({"w": wd["w"] if idx == len(parts) - 1 else "",
                        "start": round(ps, 3), "end": round(pe, 3)})
    return out


# --------------------------------------------------------------------------- 事件
@dataclass
class Event:
    kind: str
    start: float
    end: float
    action: str          # cut | trim | flag
    reason: str
    conf: str = "medium"
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"type": self.kind, "src": [round(self.start, 3), round(self.end, 3)],
                "dur": round(self.end - self.start, 3), "action": self.action,
                "reason": self.reason, "confidence": self.conf, **self.extra}


def overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def coverage(bs: float, be: float, words: list[dict]) -> float:
    if be <= bs:
        return 0.0
    return sum(overlap(bs, be, w["start"], w["end"]) for w in words if w["w"]) / (be - bs)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="一镜到底口播自剪：自动删气口/咳嗽/嗯啊/卡壳/停顿/口令")
    ap.add_argument("video")
    ap.add_argument("-o", "--out", required=True, help="输出 plan.json")
    ap.add_argument("--project-dir", required=True, help="片段与草稿素材目录（每次重剪换一个新目录）")
    ap.add_argument("--all-takes", action="store_true", help="不做「只留最后一遍」（仅调试）")
    ap.add_argument("--max-pause", type=float, default=0.32, help="停顿最多保留多久（默认 0.32s）")
    ap.add_argument("--min-cut-pause", type=float, default=0.45, help="多长的停顿才动手（默认 0.45s）")
    ap.add_argument("--lead", type=float, default=0.05, help="片头保护带（默认 0.05s）")
    ap.add_argument("--tail", type=float, default=0.06, help="片尾保护带（默认 0.06s）")
    ap.add_argument("--canvas", default="1080x1920")
    ap.add_argument("--fps", type=float, default=0.0, help="画布帧率，默认跟随素材")
    ap.add_argument("--quiet", action="store_true", help="只打印汇总")
    a = ap.parse_args(argv)

    src = Path(a.video).resolve()
    proj = Path(a.project_dir).resolve()
    (proj / "clips").mkdir(parents=True, exist_ok=True)
    info = probe(src)
    if not info["has_audio"]:
        print(json.dumps({"ok": False, "error": "素材没有音频流；一镜到底口播自剪需要人声"}, ensure_ascii=False))
        return 2
    w, h = [int(v) for v in a.canvas.lower().split("x")]
    fps = a.fps or min(60.0, max(24.0, round(info["fps"] or 30)))

    wav = proj / "_autocut.wav"
    to_wav(src, wav)
    x = read_wav(wav)
    frames = analyse(x, 16000)
    raw_words, seg_info = transcribe(x)
    wav.unlink(missing_ok=True)
    if not raw_words:
        print(json.dumps({"ok": False, "error": "ASR 没识别到任何词，无法定位气口"}, ensure_ascii=False))
        return 3

    dbs = np.array([f.db for f in frames])
    floor, peak = float(np.percentile(dbs, 10)), float(np.percentile(dbs, 95))
    thr = floor + 0.55 * (peak - floor)
    active = [f.db > thr for f in frames]
    blocks = [(s * HOP, (e - 1) * HOP + HOP) for s, e in runs(active, min_len=3)]
    words = split_words_at_gaps(raw_words, active)

    events: list[Event] = []
    take_until = 0.0

    # ---- S0 整遍重复 → 只留最后一遍
    if not a.all_takes and len(words) >= 12:
        seq = "".join(w["w"] for w in words[:6])
        occ = [i for i in range(len(words) - 5) if "".join(w["w"] for w in words[i:i + 6]) == seq]
        if len(occ) >= 2:
            keep_from = words[occ[-1]]["start"]
            take_until = max(0.0, keep_from - 0.10)
            events.append(Event("重复整遍", 0.0, take_until, "cut",
                                f"开头「{seq}」重复出现 {len(occ)} 次；按「永远用最后一遍」只留最后一遍",
                                "high", {"occurrences": len(occ), "kept_from_src": round(keep_from, 2)}))

    # ---- S2 孤立短块
    for bi, (bs, be) in enumerate(blocks):
        if be <= take_until or be - bs > 0.7 or be - bs < 0.08:
            continue
        prev_gap = bs - blocks[bi - 1][1] if bi > 0 else 9.0
        next_gap = blocks[bi + 1][0] - be if bi + 1 < len(blocks) else 9.0
        if max(prev_gap, next_gap) < 0.20:
            continue
        cov = coverage(bs, be, words)
        if cov >= 0.30:
            continue
        kind, reason, conf = classify(frames[int(bs / HOP):int(be / HOP)])
        events.append(Event(kind, max(0.0, bs - 0.04), min(info["duration"], be + 0.04), "cut",
                            reason + "；一侧有静音、且不被任何词覆盖", conf,
                            {"asr_coverage": round(cov, 2), "gaps": [round(prev_gap, 2), round(next_gap, 2)]}))

    # ---- S3 块尾/块头不被词覆盖的边角（咳嗽常紧贴字尾）
    for bi, (bs, be) in enumerate(blocks):
        if be <= take_until:
            continue
        spans, cur = [], bs
        for wd in [w for w in words if w["w"] and w["end"] > bs and w["start"] < be]:
            if wd["start"] > cur:
                spans.append((cur, min(wd["start"], be)))
            cur = max(cur, wd["end"])
        if cur < be:
            spans.append((cur, be))
        prev_gap = bs - blocks[bi - 1][1] if bi > 0 else 9.0
        next_gap = blocks[bi + 1][0] - be if bi + 1 < len(blocks) else 9.0
        for (g0, g1) in spans:
            if not (0.15 <= g1 - g0 <= 0.6):
                continue
            at_tail = abs(g1 - be) <= 0.06 and next_gap >= 0.25
            at_head = abs(g0 - bs) <= 0.06 and prev_gap >= 0.25
            if not (at_tail or at_head):
                continue
            kind, reason, conf = classify(frames[int(g0 / HOP):int(g1 / HOP)])
            events.append(Event(kind, g0, g1, "cut",
                                reason + "；紧贴字尾/字头、位于句末停顿前，且不被任何词覆盖", conf,
                                {"edge": "tail" if at_tail else "head"}))

    # ---- S4 停顿：只在开头留 max_pause 作换气，其余全剪
    for i in range(len(blocks) - 1):
        p, q = blocks[i][1], blocks[i + 1][0]
        if q <= take_until or p < take_until or q - p < a.min_cut_pause:
            continue
        keep_w = min(q - p, a.max_pause)
        head = frames[int((p + 0.06) / HOP):int((p + keep_w) / HOP)]
        head_score = float(np.mean(sorted((fr.db for fr in head), reverse=True)[:3])) if head else 99.0
        best, best_score = (q, q), float("inf")
        for k in range(1, max(1, int((q - p - keep_w) / HOP))):
            s0 = p + k * HOP
            seg = frames[int(s0 / HOP):int((s0 + keep_w) / HOP)]
            if not seg:
                continue
            sc = float(np.mean(sorted((fr.db for fr in seg), reverse=True)[:3]))
            if sc < best_score - 0.5:
                best, best_score = (s0, s0 + keep_w), sc
        # 开头够安静、或只比最安静的窗口差 6dB 以内 → 换气留开头（听感自然，且后半段噪音一定被剪掉）
        if head_score < floor + 15 or head_score <= best_score + 6:
            w0, w1 = p, p + keep_w
        elif best_score < floor + 15:
            w0, w1 = best
        else:
            w0, w1 = q, q
        for (c0, c1) in [(p, w0), (w1, q)]:
            if c1 - c0 < 0.05:
                continue
            seg = frames[int(c0 / HOP):int(c1 / HOP)]
            kind, reason, conf = classify(seg) if seg else ("长停顿", "", "high")
            if kind == "非语音杂音" or not reason:
                kind = "长停顿" if (q - p) >= a.min_cut_pause else "气口"
                reason = f"停顿 {q - p:.2f}s 只保留 {keep_w:.2f}s 换气"
                conf = "high"
            events.append(Event(kind, c0, c1, "trim", reason, conf,
                                {"pause": round(q - p, 2), "kept": [round(w0, 2), round(w1, 2)]}))

    # ---- S5 语气词（文本 + 音频独立双证据）
    for wd in words:
        if wd["start"] < take_until or not wd["w"] or wd["w"].strip(PUNCT) not in FILLERS:
            continue
        prev_end = max([w["end"] for w in words if w["w"] and w["end"] <= wd["start"] + 0.001] or [0.0])
        next_start = min([w["start"] for w in words if w["w"] and w["start"] >= wd["end"] - 0.001]
                         or [info["duration"]])
        if (wd["start"] - prev_end >= 0.05) and (next_start - wd["end"] >= 0.05):
            events.append(Event("语气词", wd["start"], wd["end"], "cut",
                                f"「{wd['w']}」{1000 * (wd['end'] - wd['start']):.0f}ms、音频上独立成块", "high"))
        else:
            events.append(Event("语气词", wd["start"], wd["end"], "flag",
                                f"「{wd['w']}」贴在词里，剪会切到字，只标记", "low"))

    # ---- S6 卡壳/重复起句
    for i in range(len(words) - 1):
        a1, b1 = words[i], words[i + 1]
        t1, t2 = a1["w"].strip(PUNCT), b1["w"].strip(PUNCT)
        if not t1 or not t2 or t1 != t2 or b1["start"] - a1["end"] > 1.2:
            continue
        if len(a1["w"]) <= len(b1["w"]) and (a1["end"] - a1["start"]) <= 0.45:
            events.append(Event("卡壳/重复起句", a1["start"], b1["start"], "cut",
                                f"「{t1}」重复、前一次更短，剪前一次到重说之间", "medium"))

    # ---- S7 摄影口令
    for wd in words:
        if wd["start"] < take_until or not wd["w"]:
            continue
        token = wd["w"].strip(PUNCT).lower()
        if token not in DIRECTOR_WORDS:
            continue
        prev_end = max([w["end"] for w in words if w["w"] and w["end"] <= wd["start"] + 0.001] or [0.0])
        next_start = min([w["start"] for w in words if w["w"] and w["start"] >= wd["end"] - 0.001]
                         or [info["duration"]])
        if (wd["start"] - prev_end >= 0.4) or (next_start - wd["end"] >= 0.4):
            events.append(Event("摄影口令", max(0.0, wd["start"] - 0.05), min(info["duration"], wd["end"] + 0.05),
                                "cut", f"口令「{wd['w']}」且与前后语音隔 ≥0.4s", "medium"))
        else:
            events.append(Event("摄影口令", wd["start"], wd["end"], "flag",
                                f"「{wd['w']}」紧贴正文，疑似误判，只标记", "low"))

    # ---- 汇总保留区间
    # 保护带按**能量块**算（不是按 ASR 词边界）：ASR 的词尾常比真实发音晚 0.1s，
    # 拿它做保护带会把咳嗽整段放回来。实测在「篓」字尾后 0.03s 下刀，回读就变成「张一龙」——
    # 所以切口离真实语音块两端至少 0.10s（尾）/ 0.06s（头），宁可留一点杂音，绝不切字。
    def guard(c0: float, c1: float) -> tuple[float, float]:
        prev_speech = max([b[1] for b in blocks if b[1] <= c0 + 0.02] or [0.0])
        next_speech = min([b[0] for b in blocks if b[0] >= c1 - 0.02] or [info["duration"]])
        return max(c0, prev_speech + 0.10), min(c1, next_speech - 0.06)

    cuts = []
    for e in events:
        if e.action not in ("cut", "trim") or e.kind == "重复整遍":
            continue          # 整遍重复由 keep_from 处理，这里不参与切口保护带
        c0, c1 = guard(max(e.start, take_until), e.end)
        if c1 > c0 + 0.03:
            cuts.append([c0, c1])
        elif e.action == "cut":
            e.action = "flag"
            e.reason += "；切口被保护带吃掉（再剪就切到字），只标记"
    cuts.sort()
    merged: list[list[float]] = []
    for c0, c1 in cuts:
        if merged and c0 <= merged[-1][1] + 0.02:
            merged[-1][1] = max(merged[-1][1], c1)
        else:
            merged.append([c0, c1])

    speech = [(max(b[0], take_until), b[1]) for b in blocks if b[1] > take_until]
    if not speech:
        print(json.dumps({"ok": False, "error": "没检测到语音块"}, ensure_ascii=False))
        return 3
    keep_from = max(0.0, speech[0][0] - a.lead)
    keep_to = min(info["duration"], speech[-1][1] + a.tail)

    keeps = [[keep_from, keep_to]]
    for c0, c1 in merged:
        nxt = []
        for s, e in keeps:
            if c1 <= s or c0 >= e:
                nxt.append([s, e])
                continue
            if c0 - s > 0.04:
                nxt.append([s, min(c0, e)])
            if e - c1 > 0.04:
                nxt.append([max(c1, s), e])
        keeps = [k for k in nxt if k[1] - k[0] > 0.12]

    # 两个切点夹出来的「纯静音小岛」（<0.35s、且低于语音阈值）没有信息量，直接丢掉（不要扩回上一段，
    # 否则会把刚剪掉的咳嗽又包回来），成片里少一个 0.2–0.3s 空镜、少一个跳切。
    cleaned = []
    for s, e in keeps:
        seg = frames[int(s / HOP):int(e / HOP)]
        quiet = bool(seg) and float(np.mean([fr.db for fr in seg])) < thr - 6
        if e - s < 0.35 and quiet:
            continue
        cleaned.append([s, e])
    keeps = cleaned

    def to_new(t: float) -> float:
        acc = 0.0
        for s, e in keeps:
            if t <= s:
                return acc
            if t < e:
                return acc + (t - s)
            acc += e - s
        return acc

    # ---- 字幕（词边界切句，≤12 字，CPS 兜底）
    kept_words = []
    for wd in words:
        if not wd["w"]:
            continue
        if wd["end"] <= keep_from or wd["start"] >= keep_to:
            continue
        if any(overlap(wd["start"], wd["end"], c0, c1) > 0.6 * (wd["end"] - wd["start"]) for c0, c1 in merged):
            continue
        kept_words.append(wd)

    text_of = lambda ws: "".join(w["w"] for w in ws).strip(PUNCT)

    # 断句：优先在 ≥0.28s 的停顿处断（中文 word 是单字，只按字数切容易切在词中间），
    # 没有停顿就一直攒到 12 字上限。没有台本/标点，偶有跨词断句属正常，精剪时整条改字即可。
    final: list[list[dict]] = []
    cur: list[dict] = []
    prev_end = None
    for wd in kept_words:
        gap = wd["start"] - prev_end if prev_end is not None else 0.0
        add = len(wd["w"].strip(PUNCT))
        if cur and (len(text_of(cur)) + add > 12 or (gap >= 0.28 and len(text_of(cur)) >= 5)):
            final.append(cur)
            cur = []
        cur.append(wd)
        prev_end = wd["end"]
    if cur:
        final.append(cur)

    subs: list[dict] = []
    for ws in final:
        txt = text_of(ws)
        if not txt:
            continue
        emph = []
        for m in EMPH_TIME.finditer(txt):
            emph = [[m.group(0), PALETTE["time"], 1.55]]
            break
        if not emph:
            for m in EMPH_PRICE.finditer(txt):
                emph = [[m.group(0), PALETTE["price"], 1.30]]
                break
        subs.append({"text": txt, "src": [round(ws[0]["start"], 2), round(ws[-1]["end"], 2)],
                     "start": round(to_new(ws[0]["start"]), 4), "end": round(to_new(ws[-1]["end"]), 4),
                     "emphasis": emph})

    total = sum(e - s for s, e in keeps)
    for i, s in enumerate(subs):
        need = len(s["text"]) / 5.2
        if s["end"] - s["start"] < need:
            limit = subs[i + 1]["start"] - 0.03 if i + 1 < len(subs) else total
            s["end"] = round(min(s["start"] + need, max(s["start"] + 0.4, limit)), 4)

    plan = {
        "mode": "D", "source": str(src), "project_dir": str(proj),
        "canvas": {"width": w, "height": h, "fps": fps},
        "source_duration": round(info["duration"], 4), "total_s": round(total, 4),
        "kept_ranges": [{"id": f"{i + 1:02d}", "start": round(s, 4), "end": round(e, 4)}
                        for i, (s, e) in enumerate(keeps)],
        "subtitle_style": {"size": 11, "y": -0.34, "line_max_width": 0.82, "font": "字语云黑宋"},
        "subtitles": subs,
    }
    Path(a.out).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    report = {
        "ok": True, "source": str(src), "project_dir": str(proj), "canvas": plan["canvas"],
        "src_duration": round(info["duration"], 3), "total_s": round(total, 3),
        "removed_s": round(info["duration"] - total, 3),
        "thresholds": {"floor_db": round(floor, 1), "peak_db": round(peak, 1), "thr_db": round(thr, 1),
                       "max_pause": a.max_pause, "min_cut_pause": a.min_cut_pause},
        "kept_ranges": plan["kept_ranges"], "subtitles": len(subs),
        "events": [e.as_dict() for e in sorted(events, key=lambda e: e.start)],
        "counts": {k: sum(1 for e in events if e.kind == k and e.action in ("cut", "trim"))
                   for k in sorted({e.kind for e in events})},
        "flags": [e.as_dict() for e in events if e.action == "flag"],
    }
    (proj / "autocut.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({k: report[k] for k in ("ok", "total_s", "removed_s", "kept_ranges",
                                             "subtitles", "counts", "thresholds")},
                     ensure_ascii=False, indent=2))
    if not a.quiet:
        for e in report["events"]:
            tag = {"cut": "CUT ", "trim": "TRIM", "flag": "FLAG"}[e["action"]]
            print(f'{tag} {e["src"][0]:7.2f}-{e["src"][1]:7.2f} {e["type"]:18s} {e["confidence"]:6s} {e["reason"]}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
