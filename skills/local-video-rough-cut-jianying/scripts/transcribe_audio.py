# -*- coding: utf-8 -*-
"""把一条音轨转成「句级时间码 + 文本」，作为音频二创混剪的配画依据。

**必须用 ASR 环境（asrenv）跑**，不要用写草稿的 jyenv：
    E:\\auto_cut\\tools\\asrenv\\Scripts\\python.exe scripts\\transcribe_audio.py voice.m4a -o voice.json --srt voice.srt

产物
----
* `voice.json`  —— {"language","duration","segments":[{"start","end","text","no_speech","logprob"}]}
* `voice.srt`   —— 可选，人工核对用

要点（踩过的坑）
----------------
* **不要**把音频文件直接丢给 faster_whisper：av>=16 会崩（`metadata_errors`）。
  先用 ffmpeg 转 16 kHz 单声道 s16le wav，再把 numpy 数组喂给模型。
* `initial_prompt="以下是普通话的句子。"` 必加，否则常输出繁体，污染字幕。
* `condition_on_previous_text=False`：避免长音频里串句。
* 识别结果只是「素材」，不是成稿：断句、语义强调由 agent 按
  `references\\subtitle-presentation-spec.md` 重排（7–12 字/条）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: E402

FFMPEG = _paths.ffmpeg()
MODELS = {"turbo": str(_paths.model_dir("turbo")), "small": str(_paths.model_dir("small"))}


def to_wav(src: Path, out: Path) -> None:
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-vn",
                        "-ac", "1", "-ar", "16000", "-acodec", "pcm_s16le", str(out)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 转 wav 失败：{r.stderr[-400:]}")


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def srt_time(t: float) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}".replace(".", ",")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="音轨 → 句级时间码 JSON（faster-whisper 本地识别）")
    ap.add_argument("audio", help="音频文件（m4a/wav/mp3…）")
    ap.add_argument("-o", "--out", required=True, help="输出 json 路径")
    ap.add_argument("--srt", default=None, help="可选：输出 srt 路径")
    ap.add_argument("--model", default="turbo", choices=sorted(MODELS), help="turbo(默认) / small(更快)")
    ap.add_argument("--language", default="zh")
    ap.add_argument("--prompt", default="以下是普通话的句子。")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compute-type", default="int8")
    args = ap.parse_args(argv)

    from faster_whisper import WhisperModel

    src = Path(args.audio).resolve()
    if not src.exists():
        print(json.dumps({"ok": False, "error": f"找不到音频 {src}"}, ensure_ascii=False))
        return 2
    model_dir = MODELS[args.model]
    if not Path(model_dir).exists():
        print(json.dumps({"ok": False, "error": f"模型目录不存在：{model_dir}"}, ensure_ascii=False))
        return 2

    work = src.parent
    wav = work / "_asr_tmp.wav"
    to_wav(src, wav)
    try:
        model = WhisperModel(model_dir, device=args.device, compute_type=args.compute_type)
        segments, info = model.transcribe(
            read_wav(wav), language=args.language, vad_filter=True,
            word_timestamps=True, condition_on_previous_text=False,
            initial_prompt=args.prompt,
        )
        segs = []
        for s in segments:
            text = s.text.strip()
            if not text:
                continue
            segs.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": text,
                         "no_speech": round(float(s.no_speech_prob), 3),
                         "logprob": round(float(s.avg_logprob), 3)})
    finally:
        wav.unlink(missing_ok=True)

    payload = {"ok": True, "audio": str(src), "language": info.language,
               "duration": round(info.duration, 3), "model": args.model, "segments": segs}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.srt:
        lines = []
        for i, s in enumerate(segs, 1):
            lines += [str(i), f"{srt_time(s['start'])} --> {srt_time(s['end'])}", s["text"], ""]
        Path(args.srt).write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({k: v for k, v in payload.items() if k != "segments"}, ensure_ascii=False))
    print("segments:", len(segs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
