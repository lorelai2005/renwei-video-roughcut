# -*- coding: utf-8 -*-
"""从链接或本地视频里把「原生配音」抽成一条可直接进剪映的音轨。

支持三种来源
------------
1. 本地视频文件（.mp4/.mov/.mkv…）：直接抽音轨；
2. 分享链接（抖音 / 视频号 / B站 / YouTube…）：优先 yt-dlp -x 提取；
3. 直链（.mp4/.m4a/.mp3… 结尾）：yt-dlp 失败时退回 ffmpeg 直接拉流。

输出统一为 m4a（AAC 192k / 44.1kHz / 立体声），可选截断到指定长度，
并打印一份 JSON（来源类型、所用方法、时长、输出路径），便于下一步接 ASR。

用法
----
    # 本地文件
    python extract_source_audio.py "C:\\素材\\原视频.mp4" -o "proj\\audio\\voice.m4a"
    # 分享链接
    python extract_source_audio.py "https://v.douyin.com/xxxx/" -o "proj\\audio\\voice.m4a"
    # 只要前 30.4 秒
    python extract_source_audio.py "<链接>" -o voice.m4a --trim-to 30.4
    # 自定义 yt-dlp 位置（默认自动找 PATH / 本机已装位置）
    python extract_source_audio.py "<链接>" -o voice.m4a --ytdlp "C:\\...\\yt-dlp.exe"

注意
----
* 抖音/视频号这类链接常要登录态：yt-dlp 报 403/需 cookies 时，让用户把原视频下载到本地，
  再用「本地文件」这条路；脚本会把失败原因原样带出来，不静默降级成空音频。
* 只抽音频，不下载视频（`-x`），除非加 `--keep-video`。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: E402

FFMPEG = _paths.ffmpeg()
FFPROBE = _paths.ffprobe()
YTDLP_CANDIDATES = [os.environ.get("YTDLP", ""), _paths.ytdlp() or "",
                    shutil.which("yt-dlp") or ""]
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".flv", ".ts"}


def find_ytdlp(explicit: str | None) -> str | None:
    for c in ([explicit] if explicit else []) + YTDLP_CANDIDATES:
        if c and Path(c).exists():
            return str(c)
    return None


def run(cmd: list[str], timeout: int = 1800):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def probe_duration(path: Path) -> float:
    r = run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    try:
        return round(float(r.stdout.strip()), 3)
    except Exception:
        return 0.0


def to_m4a(src: Path, out: Path, trim_to: float | None) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG, "-v", "error", "-y", "-i", str(src)]
    if trim_to:
        cmd += ["-t", f"{trim_to:.3f}"]
    cmd += ["-vn", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", str(out)]
    r = run(cmd)
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"ffmpeg 抽音频失败：{r.stderr[-500:]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从链接/本地视频提取原生配音音轨")
    ap.add_argument("source", help="视频链接或本地视频文件路径")
    ap.add_argument("-o", "--out", required=True, help="输出 m4a 路径")
    ap.add_argument("--trim-to", type=float, default=None, help="截取前 N 秒（对齐成片时长）")
    ap.add_argument("--ytdlp", default=None, help="yt-dlp 可执行文件路径")
    ap.add_argument("--keep-video", action="store_true", help="保留 yt-dlp 下载的视频文件")
    ap.add_argument("--cookies", default=None, help="可选的 cookies.txt（抖音等需要登录态时）")
    args = ap.parse_args(argv)

    out = Path(args.out).resolve()
    src = args.source.strip()
    local = Path(src)
    report: dict = {"source": src, "out": str(out), "trim_to": args.trim_to}

    if local.exists() and local.suffix.lower() in VIDEO_EXT | {".m4a", ".mp3", ".wav", ".aac"}:
        report["method"] = "local-file"
        to_m4a(local, out, args.trim_to)
    else:
        ytdlp = find_ytdlp(args.ytdlp)
        method, err = None, ""
        if ytdlp:
            tmp = Path(tempfile.mkdtemp(prefix="src_audio_"))
            cmd = [ytdlp, "--no-playlist", "--no-warnings", "-x", "--audio-format", "m4a",
                   "--audio-quality", "0", "-o", str(tmp / "%(title).80s.%(ext)s")]
            if args.cookies:
                cmd += ["--cookies", args.cookies]
            if not args.keep_video:
                cmd += ["--no-keep-video"]
            cmd.append(src)
            r = run(cmd)
            produced = sorted(tmp.glob("*.m4a"))
            if r.returncode == 0 and produced:
                to_m4a(produced[0], out, args.trim_to)
                method = "yt-dlp"
                if not args.keep_video:
                    shutil.rmtree(tmp, ignore_errors=True)
            else:
                err = (r.stderr or r.stdout)[-600:]
        if method is None:
            # 退回直链拉流
            report["method"] = "ffmpeg-direct"
            report["ytdlp_error"] = err[-400:] if err else "yt-dlp 不可用"
            cmd = [FFMPEG, "-v", "error", "-y", "-i", src, "-vn",
                   "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2"]
            if args.trim_to:
                cmd += ["-t", f"{args.trim_to:.3f}"]
            cmd.append(str(out))
            r = run(cmd)
            if r.returncode != 0 or not out.exists():
                report["ok"] = False
                report["error"] = ("链接解析失败：yt-dlp 与 ffmpeg 直连都没拿到音频。"
                                   "多数情况是平台需要登录态 —— 请把原视频下载成本地文件后重新提取。"
                                   f" 细节：{(r.stderr or '')[-400:]}")
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 2
        else:
            report["method"] = method

    report["ok"] = out.exists() and out.stat().st_size > 10_000
    report["bytes"] = out.stat().st_size if out.exists() else 0
    report["duration_s"] = probe_duration(out)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
