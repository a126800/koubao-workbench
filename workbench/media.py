#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频取证 / 素材抠取（全部走 ffmpeg，无第三方库）。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path


def ffmpeg() -> str:
    for d in (os.environ.get("FFMPEG_DIR", ""),
              r"D:/AI数字人剪辑系统_还原版_20261203/runtime/toolchain",
              str(Path(__file__).parent.parent / "runtime" / "toolchain")):
        if d and (Path(d) / "ffmpeg.exe").exists():
            return str(Path(d) / "ffmpeg.exe")
    p = shutil.which("ffmpeg")
    if not p:
        raise RuntimeError("找不到 ffmpeg")
    return p


def run(cmd: list[str]) -> tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def probe(path: str | Path) -> dict:
    ff = ffmpeg()
    _, out = run([ff, "-hide_banner", "-i", str(path), "-f", "null", "-"])
    d = {"path": str(path), "duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "vcodec": "", "acodec": ""}
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if m:
        d["duration"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 3)
    m = re.search(r"Video: (\w+).*?(\d{2,5})x(\d{2,5})", out)
    if m:
        d["vcodec"], d["width"], d["height"] = m.group(1), int(m.group(2)), int(m.group(3))
    m = re.search(r"(\d+(?:\.\d+)?) fps", out)
    if m:
        d["fps"] = float(m.group(1))
    m = re.search(r"Audio: (\w+)", out)
    if m:
        d["acodec"] = m.group(1)
    return d


def extract_audio(src: str | Path, out: str | Path, ar: int = 16000) -> Path:
    ff = ffmpeg()
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    run([ff, "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", str(ar),
         "-c:a", "pcm_s16le", str(p)])
    return p


def wav_duration(path: str | Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return round(w.getnframes() / float(w.getframerate() or 1), 3)
    except Exception:
        return probe(path)["duration"]


def scene_cuts(src: str | Path, threshold: float = 0.3) -> list[float]:
    ff = ffmpeg()
    _, out = run([ff, "-hide_banner", "-i", str(src), "-filter_complex",
                  "select='gt(scene,%s)',showinfo" % threshold, "-f", "null", "-"])
    return [round(float(t), 3) for t in re.findall(r"pts_time:([\d.]+)", out)]


def grab_frame(src: str | Path, t: float, out: str | Path) -> Path:
    ff = ffmpeg()
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    run([ff, "-y", "-v", "error", "-ss", "%.3f" % t, "-i", str(src), "-frames:v", "1", str(p)])
    return p


def cut_clip(src: str | Path, t0: float, t1: float, out: str | Path) -> Path:
    ff = ffmpeg()
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    # 先试无损流拷贝（快），不行再重编码
    code, _ = run([ff, "-y", "-v", "error", "-ss", "%.3f" % t0, "-to", "%.3f" % t1,
                   "-i", str(src), "-c", "copy", "-movflags", "+faststart", str(p)])
    if code != 0 or not p.exists() or p.stat().st_size < 20000:
        run([ff, "-y", "-v", "error", "-ss", "%.3f" % t0, "-to", "%.3f" % t1,
             "-i", str(src), "-c:v", "libx264", "-crf", "22", "-c:a", "aac", str(p)])
    return p


def dhash(img: str | Path) -> str:
    """9x8 灰度差分哈希（64bit，十六进制）。用 ffmpeg 出一帧 raw 数据，免 PIL。"""
    ff = ffmpeg()
    code, out = run([ff, "-v", "error", "-i", str(img), "-vf", "scale=9:8:flags=area",
                     "-f", "rawvideo", "-pix_fmt", "gray", "-"])
    raw = out.encode("latin1", "ignore")[:72]
    if len(raw) < 72:
        return ""
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (1 if raw[y * 9 + x] > raw[y * 9 + x + 1] else 0)
    return "%016x" % bits


def hamming(a: str, b: str) -> int:
    if not a or not b or len(a) != len(b):
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")
