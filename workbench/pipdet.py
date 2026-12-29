#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画中画（PiP / 插入素材）检测与抠取。

口播号常见的做法：人物铺底 + 一块「截图 / 录屏 / 手机框」贴在画面中间。
这块区域的特征是 —— 边框以内**几乎不动**（哪怕是录屏滚动，外面的手机壳/边框也是死的），
而人物和背景一直在动。所以用「时间稳定区」找矩形就够了，不需要模型。

流程：
  1. ffmpeg 抽小图（默认 120 宽、4fps、灰度、rawvideo），逐帧比较
  2. 窗口内累计每像素变化量 → 稳定掩码
  3. 稳定掩码里找最大的轴对齐矩形（行带 + 列带 + 连续段）
  4. 相邻窗口矩形相近就合并成时间段
  5. 按矩形 crop 出图片 / 视频片段
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent


def ffmpeg() -> str:
    for d in (os.environ.get("FFMPEG_DIR", ""),
              r"D:/AI数字人剪辑系统_还原版_20261203/runtime/toolchain",
              str(Path(__file__).parent.parent / "runtime" / "toolchain")):
        if d and (Path(d) / "ffmpeg.exe").exists():
            return str(Path(d) / "ffmpeg.exe")
    p = __import__("shutil").which("ffmpeg")
    if not p:
        raise RuntimeError("找不到 ffmpeg")
    return p


def frame_size(src: str) -> tuple[int, int, float]:
    ff = ffmpeg()
    r = subprocess.run([ff, "-hide_banner", "-i", str(src), "-f", "null", "-"],
                       capture_output=True)
    out = (r.stdout + r.stderr).decode("utf-8", "replace")
    m = re.search(r"Video: \w+.*?(\d{2,5})x(\d{2,5})", out)
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else 0.0
    return (int(m.group(1)), int(m.group(2)), dur) if m else (0, 0, dur)


def iter_gray(src: str | Path, fps: float = 4.0, width: int = 120):
    """逐帧产 (t, bytes)；frame = width x height 的灰度原始数据。"""
    ff = ffmpeg()
    W0, H0, dur = frame_size(src)
    if not W0:
        return
    h = max(2, int(round(H0 * width / W0)))
    h -= h % 2
    cmd = [ff, "-v", "error", "-i", str(src), "-vf",
           "fps=%s,scale=%d:%d,format=gray" % (fps, width, h),
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = width * h
    i = 0
    try:
        while True:
            buf = p.stdout.read(n)
            if not buf or len(buf) < n:
                break
            yield (i / fps, buf)
            i += 1
    finally:
        p.stdout.close()
        p.wait()


def _static_rect(frames: list[bytes], w: int, h: int, *, tol: int = 7) -> tuple[int, int, int, int] | None:
    """在若干帧里找「一直不动」的矩形（行带 + 列带，像素坐标）。"""
    if len(frames) < 3:
        return None
    steps = len(frames) - 1
    n = w * h
    acc = [0] * n
    for a, b in zip(frames, frames[1:]):
        for i in range(n):
            d = a[i] - b[i]
            if d < 0:
                d = -d
            acc[i] += d if d < 32 else 32
    thr = tol * steps
    st = bytearray(1 if acc[i] <= thr else 0 for i in range(n))
    rows = [0.0] * h
    for y in range(h):
        base = y * w
        rows[y] = sum(st[base:base + w]) / w
    bands = []
    y = 0
    while y < h:
        if rows[y] >= 0.40:
            y0 = y
            while y < h and rows[y] >= 0.40:
                y += 1
            if y - y0 >= h * 0.10:
                bands.append((y0, y))
        else:
            y += 1
    if not bands:
        return None
    y0, y1 = max(bands, key=lambda b: b[1] - b[0])
    cols = [0.0] * w
    for x in range(w):
        s = 0
        for y in range(y0, y1):
            s += st[y * w + x]
        cols[x] = s / (y1 - y0)
    runs = []
    x = 0
    while x < w:
        if cols[x] >= 0.45:
            x0 = x
            while x < w and cols[x] >= 0.45:
                x += 1
            if x - x0 >= w * 0.15:
                runs.append((x0, x))
        else:
            x += 1
    if not runs:
        return None
    x0, x1 = max(runs, key=lambda r: r[1] - r[0])
    return (x0, y0, x1 - x0, y1 - y0)


def detect(src: str | Path, *, fps: float = 4.0, width: int = 120,
           win: int = 9, stride: int = 4, min_area: float = 0.06,
           max_area: float = 0.80) -> list[dict]:
    """返回 [{t0,t1,rect:(x,y,w,h) 归一化 0~1, samples}]"""
    W0, H0, dur = frame_size(src)
    if not W0:
        return []
    frames = []
    hits = []
    idx = 0
    for t, buf in iter_gray(src, fps, width):
        frames.append((t, buf))
        idx += 1
        if len(frames) < win:
            continue
        if idx % stride:
            continue
        window = [b for _, b in frames[-win:]]
        h = len(window[0]) // width
        rect = _static_rect(window, width, h)
        if rect:
            x, y, rw, rh = rect
            area = (rw * rh) / float(width * h)
            cx, cy = (x + rw / 2) / width, (y + rh / 2) / h
            if min_area <= area <= 0.90 and 0.25 <= rw / width <= 0.95 and 0.15 <= rh / h <= 0.95:
                # 不能整幅都静止（贴满四边说明没人动 / 全屏录屏）
                if (x > 0 or y > 0) and not (x <= 1 and y <= 1 and x + rw >= width - 2 and y + rh >= h - 2):
                    hits.append({"t": frames[-win][0], "t1": t,
                                 "rect": [x / width, y / h, rw / width, rh / h],
                                 "score": round(area, 3)})
        frames = frames[-win:]
    # 合并相邻
    segs: list[dict] = []
    for hit in hits:
        if segs:
            last = segs[-1]
            same = all(abs(a - b) < 0.08 for a, b in zip(last["rect"], hit["rect"]))
            if same and hit["t"] - last["t1"] < 3.0:
                last["t1"] = hit["t1"]
                last["samples"] += 1
                continue
        segs.append({"t0": hit["t"], "t1": hit["t1"], "rect": hit["rect"], "samples": 1})
    return [s for s in segs if s["t1"] - s["t0"] >= 1.5]


def expand_rect(src: str | Path, t: float, rect, *, thr: float = 10.0,
                max_frac: float = 0.38) -> list[float]:
    """把稳定区外扩到它所在的「边界线」上（截图/手机的边框）。

    稳定区往往只是屏幕中间的内容，边框/状态栏会被裁掉；沿着四条边往外扫，
    碰到连续整行/整列都有强梯度的那条线就是插入块的边界。
    """
    ff = ffmpeg()
    W, H, _ = frame_size(src)
    if not W:
        return rect
    w = 240
    h = max(2, int(round(H * w / W)))
    h -= h % 2
    cmd = [ff, "-v", "error", "-ss", "%.2f" % max(0.0, t), "-i", str(src), "-frames:v", "1",
           "-vf", "scale=%d:%d,format=gray" % (w, h), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    if len(raw) < w * h:
        return rect
    x0, y0, rw, rh = [int(round(v * d)) for v, d in zip(rect, (w, h, w, h))]
    x1, y1 = min(w, x0 + rw), min(h, y0 + rh)

    def col_s(x, ya, yb):
        s = 0
        for y in range(ya, yb):
            d = raw[y * w + x] - raw[y * w + x - 1]
            s += d if d >= 0 else -d
        return s / max(1, yb - ya)

    def row_s(y, xa, xb):
        s = 0
        for x in range(xa, xb):
            d = raw[y * w + x] - raw[(y - 1) * w + x]
            s += d if d >= 0 else -d
        return s / max(1, xb - xa)

    lim_x, lim_y = int(w * max_frac), int(h * max_frac)
    for _ in range(2):
        for x in range(max(1, x0), max(1, x0 - lim_x), -1):
            if col_s(x, y0, y1) > thr:
                x0 = x
                break
        for x in range(min(w - 1, x1), min(w - 1, x1 + lim_x)):
            if col_s(x, y0, y1) > thr:
                x1 = x
                break
        for y in range(max(1, y0), max(1, y0 - lim_y), -1):
            if row_s(y, x0, x1) > thr:
                y0 = y
                break
        for y in range(min(h - 1, y1), min(h - 1, y1 + lim_y)):
            if row_s(y, x0, x1) > thr:
                y1 = y
                break
    return [x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h]


def crop_image(src: str | Path, t: float, rect, out: str | Path, pw: int = 0) -> Path:
    """按归一化矩形裁一帧。pw>0 时把裁出来的图放大到 pw 宽。"""
    ff = ffmpeg()
    W, H, _ = frame_size(src)
    x, y, w, h = [int(round(v * d)) for v, d in zip(rect, (W, H, W, H))]
    x, y = max(0, x), max(0, y)
    w, h = min(w, W - x), min(h, H - y)
    w -= w % 2
    h -= h % 2
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    vf = "crop=%d:%d:%d:%d" % (w, h, x, y)
    if pw and pw > w:
        vf += ",scale=%d:-2:flags=lanczos" % pw
    subprocess.run([ff, "-y", "-v", "error", "-ss", "%.2f" % max(0.0, t), "-i", str(src),
                    "-frames:v", "1", "-vf", vf, str(p)], capture_output=True)
    return p


def crop_clip(src: str | Path, t0: float, t1: float, rect, out: str | Path,
              upscale: int = 0) -> Path:
    ff = ffmpeg()
    W, H, _ = frame_size(src)
    x, y, w, h = [int(round(v * d)) for v, d in zip(rect, (W, H, W, H))]
    x, y = max(0, x), max(0, y)
    w = min(w, W - x) - min(w, W - x) % 2
    h = min(h, H - y) - min(h, H - y) % 2
    vf = "crop=%d:%d:%d:%d" % (w, h, x, y)
    if upscale and upscale > w:
        vf += ",scale=%d:-2:flags=lanczos" % upscale
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ff, "-y", "-v", "error", "-ss", "%.2f" % t0, "-to", "%.2f" % t1,
                    "-i", str(src), "-vf", vf, "-an", "-c:v", "libx264", "-crf", "20",
                    "-movflags", "+faststart", str(p)], capture_output=True)
    return p


if __name__ == "__main__":
    src = sys.argv[1]
    segs = detect(src)
    print("检测到画中画段落：", json_dumps := __import__("json").dumps(segs, ensure_ascii=False, indent=1))
    if len(sys.argv) > 2 and segs:
        base = Path(sys.argv[2])
        for i, s in enumerate(segs):
            t = (s["t0"] + s["t1"]) / 2
            print("crop", i, crop_image(src, t, s["rect"], base / ("pip_%02d.jpg" % i)))
