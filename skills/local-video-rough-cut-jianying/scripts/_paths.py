# -*- coding: utf-8 -*-
"""跨平台路径解析（Windows / macOS 同一份脚本都能跑）。

优先级统一为：**环境变量 → setup/detected.json → 平台默认值 → PATH 里能找到的**。
所以换机时只要 `setup/check_env.py` 生成一次 `detected.json`，或在 shell 里 export 几个变量，
不用改任何脚本。

环境变量
--------
    CUT_TOOLS        工具链根目录（含 ffmpeg/ models/ …）
    CUT_DRAFT_ROOT   剪映草稿根目录
    CUT_MODELS       模型根目录（默认 <CUT_TOOLS>/models）
    FFMPEG/FFPROBE   单独指定这两个可执行文件
    YTDLP            yt-dlp 可执行文件
    YUNET            人脸模型 onnx（**必须 ASCII 路径**）

平台默认值
----------
    Windows: CUT_TOOLS=E:\\auto_cut\\tools    草稿=E:\\草稿\\JianyingPro Drafts
    macOS  : CUT_TOOLS=~/autocut/tools        草稿=~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
SKILL = Path(__file__).resolve().parent.parent            # .../local-video-rough-cut-jianying

MAC_HOME_TOOLS = Path.home() / "autocut" / "tools"
MAC_DRAFT_ROOT = Path.home() / "Movies/JianyingPro/User Data/Projects/com.lveditor.draft"
WIN_TOOLS = Path(r"E:\auto_cut\tools")
WIN_DRAFT_ROOT = Path(r"E:\草稿\JianyingPro Drafts")
BREW_FFMPEG = ["/opt/homebrew/bin", "/usr/local/bin"]      # Apple Silicon / Intel


def _detected() -> dict:
    p = SKILL / "setup" / "detected.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


DET = _detected()


def _first_existing(*cands) -> Path | None:
    for c in cands:
        if not c:
            continue
        p = Path(str(c)).expanduser()
        if p.exists():
            return p
    return None


def tool_root() -> Path:
    p = _first_existing(os.environ.get("CUT_TOOLS"), DET.get("tool_root"),
                        MAC_HOME_TOOLS if IS_MAC else (WIN_TOOLS if IS_WIN else None),
                        "/opt/auto_cut/tools")
    return p or (MAC_HOME_TOOLS if IS_MAC else WIN_TOOLS)


def models_dir() -> Path:
    p = _first_existing(os.environ.get("CUT_MODELS"), DET.get("models_dir"), tool_root() / "models")
    return p or (tool_root() / "models")


def draft_root() -> Path:
    p = _first_existing(os.environ.get("CUT_DRAFT_ROOT"), DET.get("draft_root"),
                        MAC_DRAFT_ROOT if IS_MAC else (WIN_DRAFT_ROOT if IS_WIN else None))
    return p or (MAC_DRAFT_ROOT if IS_MAC else WIN_DRAFT_ROOT)


def _bin(env_key: str, name: str, *extra) -> str:
    """找可执行文件：环境变量 → PATH → 工具根 → 常见安装位。找不到就把名字原样返回，
    让调用方在真正执行时报「找不到 ffmpeg」，比静默用错路径好。"""
    env = os.environ.get(env_key)
    if env and Path(env).expanduser().exists():
        return str(Path(env).expanduser())
    hit = shutil.which(name)
    if hit:
        return hit
    for sub in (f"ffmpeg/{name}", f"ffmpeg/{name}.exe", f"bin/{name}"):
        p = tool_root() / sub
        if p.exists():
            return str(p)
    for base in extra:
        p = Path(base) / (name + (".exe" if IS_WIN else ""))
        if p.exists():
            return str(p)
    return name


def ffmpeg() -> str:
    return _bin("FFMPEG", "ffmpeg", *BREW_FFMPEG)


def ffprobe() -> str:
    return _bin("FFPROBE", "ffprobe", *BREW_FFMPEG)


def ytdlp() -> str | None:
    env = os.environ.get("YTDLP")
    cands = [env, shutil.which("yt-dlp"), shutil.which("yt_dlp"),
             tool_root() / "bin" / ("yt-dlp.exe" if IS_WIN else "yt-dlp"),
             Path.home() / "AppData/Local/Programs/Python/Python312/Scripts/yt-dlp.exe",
             Path("/opt/homebrew/bin/yt-dlp"), Path("/usr/local/bin/yt-dlp")]
    for c in cands:
        if c and Path(str(c)).expanduser().exists():
            return str(Path(str(c)).expanduser())
    return None


def _looks_ascii(p: Path) -> bool:
    try:
        str(p).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def yunet() -> str:
    """人脸模型路径。cv2 读不了非 ASCII 路径的 onnx，所以优先挑 ASCII 位置。"""
    cands = [os.environ.get("YUNET"),
             DET.get("yunet"),
             models_dir() / "cvface" / "yunet.onnx",
             tool_root() / "models" / "cvface" / "yunet.onnx",
             Path("/tmp/cvface/yunet.onnx")]
    for c in cands:
        if c and Path(str(c)).expanduser().exists():
            return str(Path(str(c)).expanduser())
    return str(models_dir() / "cvface" / "yunet.onnx")


def yunet_url() -> str:
    return ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
            "models/face_detection_yunet/face_detection_yunet_2023mar.onnx")


def model_dir(which: str = "turbo") -> Path:
    key = {"turbo": "model_turbo", "small": "model_small"}.get(which)
    p = _first_existing(DET.get(key) if key else None,
                        models_dir() / f"faster-whisper-large-v3-{which}" if which != "small"
                        else models_dir() / "faster-whisper-small")
    if p:
        return p
    name = "faster-whisper-large-v3-turbo" if which == "turbo" else "faster-whisper-small"
    return models_dir() / name


def describe() -> dict:
    return {
        "platform": "windows" if IS_WIN else ("macos" if IS_MAC else sys.platform),
        "skill_dir": str(SKILL),
        "tool_root": str(tool_root()),
        "models_dir": str(models_dir()),
        "draft_root": str(draft_root()),
        "ffmpeg": ffmpeg(),
        "ffprobe": ffprobe(),
        "ytdlp": ytdlp(),
        "yunet": yunet(),
        "yunet_ascii_ok": _looks_ascii(Path(yunet())),
        "model_turbo": str(model_dir("turbo")),
        "model_small": str(model_dir("small")),
    }


if __name__ == "__main__":
    print(json.dumps(describe(), ensure_ascii=False, indent=2))
