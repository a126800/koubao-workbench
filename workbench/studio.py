#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""匹配 + 字幕 + 合成出片（比例 3:4 / 9:16 / 16:9，画质 1080p / 1K）。"""
from __future__ import annotations

import math
import re
from pathlib import Path

import media

RATIOS = {
    "9:16": (9, 16),
    "3:4": (3, 4),
    "16:9": (16, 9),
}


def target_size(ratio: str, quality: str) -> tuple[int, int]:
    w, h = RATIOS[ratio]
    short = 1080 if quality.lower() in ("1080", "1080p") else 1024   # 1K = 短边 1024
    if w < h:
        W, H = short, round(short * h / w)
    else:
        W, H = round(short * w / h), short
    return W - W % 2, H - H % 2


# ---------------------------------------------------------------- 关键词

STOP = set("的了呢吧啊呀就是都也还很这个那个我们你们他们一个没有可以什么怎么这样那样然后因为所以但是"
           "如果已经现在还是不是这些那些自己东西时候一样感觉真的其实大家朋友今天明天昨天".split()) 


def keywords(text: str) -> set[str]:
    t = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", " ", text or "")
    out: set[str] = set()
    for tok in t.split():
        if len(tok) == 1:
            continue
        for i in range(len(tok) - 1):                 # 中文二元组
            g = tok[i:i + 2]
            if g not in STOP:
                out.add(g)
        if tok.isdigit() and len(tok) >= 2:
            out.add(tok)
    return out


def score(item_kw: set[str], asset_tags: str) -> float:
    if not item_kw or not asset_tags:
        return 0.0
    akw = keywords(asset_tags)
    if not akw:
        return 0.0
    return len(item_kw & akw) / math.sqrt(len(item_kw) + 1)


# ---------------------------------------------------------------- 匹配

def match(items: list[dict], assets: list[dict], *, prefer: str = "image",
          max_inserts: int = 12, min_gap: float = 2.5, min_score: float = 0.15) -> list[dict]:
    """每句文案配一个素材；同一素材可重复，但相邻插播要有间隔。"""
    pool = [a for a in assets if a["kind"] == prefer] or assets
    rows, used, last_t = [], set(), -99.0
    for it in items:
        if it["start"] - last_t < min_gap:
            continue
        if len(rows) >= max_inserts:
            break
        kw = keywords(it.get("text", ""))
        best, best_s = None, 0.0
        for a in pool:
            s = score(kw, a.get("tags") or "")
            if a["id"] in used:
                s *= 0.85
            if s > best_s:
                best, best_s = a, s
        if best is None or best_s < min_score:
            # 没有内容命中的句子，按时间顺序轮换兜底，保证画面不空
            if not pool:
                continue
            best = pool[len(rows) % len(pool)]
            best_s = 0.0
        dur = min(4.0, max(1.5, (it["end"] - it["start"]) * 0.9))
        rows.append({"asset_id": best["id"], "path": best["path"], "kind": best["kind"],
                     "t0": round(it["start"] + 0.4, 2), "t1": round(it["start"] + 0.4 + dur, 2),
                     "mode": "pip" if best["kind"] == "image" else "full",
                     "score": round(best_s, 3), "text": it.get("text", "")[:24]})
        used.add(best["id"])
        last_t = it["start"]
    return rows


# ---------------------------------------------------------------- 字幕

ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: K,{font},{size},&H00FFFFFF,&H0000D4FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,{ol},{sh},2,50,50,{mv},134

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ts(t: float) -> str:
    t = max(0.0, t)
    return "%d:%02d:%05.2f" % (int(t // 3600), int(t % 3600 // 60), t % 60)


def build_ass(items: list[dict], out: str | Path, size: tuple[int, int],
              font: str = "微软雅黑", max_chars: int = 13) -> Path:
    W, H = size
    fs = max(34, round(W * 0.055))
    head = ASS_HEAD.format(w=W, h=H, font=font, size=fs, ol=max(3, round(W * 0.004)),
                           sh=max(1, round(W * 0.002)), mv=round(H * 0.155))
    lines = [head]
    for it in items:
        txt = str(it.get("text") or "").strip()
        if not txt:
            continue
        chunks = [txt[i:i + max_chars] for i in range(0, len(txt), max_chars)]
        span = max(0.5, it["end"] - it["start"])
        step = span / len(chunks)
        for i, ch in enumerate(chunks):
            a = it["start"] + i * step
            b = it["start"] + (i + 1) * step if i + 1 < len(chunks) else it["end"]
            lines.append("Dialogue: 0,%s,%s,K,,0,0,0,,%s" % (_ts(a), _ts(b), ch))
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return p


# ---------------------------------------------------------------- 合成

def _esc(p: str | Path) -> str:
    return "'%s'" % Path(p).resolve().as_posix().replace(":", r"\:")


def render(main: str | Path, out: str | Path, *, size: tuple[int, int], edl: list[dict],
           ass: str | Path | None = None, crf: int = 20, preset: str = "medium") -> Path:
    """主轨铺底 → 按 EDL 插播素材 → 烧字幕 → 出片。"""
    ff = media.ffmpeg()
    W, H = size
    inputs = ["-i", str(main)]
    flt = ["[0:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1[base]"
           % (W, H, W, H)]
    cur = "base"
    idx = 1
    for row in edl:
        src = Path(row["path"])
        if not src.exists():
            continue
        if row["kind"] == "clip":
            inputs += ["-ss", "%.2f" % float(row.get("clip_t0", 0)), "-t", "%.2f" % (row["t1"] - row["t0"]),
                       "-i", str(src)]
        else:
            inputs += ["-i", str(src)]
        tag = "s%d" % idx
        if row["mode"] == "full":
            flt.append("[%d:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1,"
                       "format=yuv420p[%s]" % (idx, W, H, W, H, tag))
            flt.append("[%s][%s]overlay=0:0:enable='between(t,%.2f,%.2f)'[v%d]"
                       % (cur, tag, row["t0"], row["t1"], idx))
        else:
            pw = int(W * 0.58)
            py = int(H * 0.14)
            # 白边用 pad 做，drawbox 的 t= 参数在部分精简版 ffmpeg 里不认
            flt.append("[%d:v]scale=%d:-2,setsar=1,pad=iw+8:ih+8:4:4:color=white@0.92[%s]"
                       % (idx, pw, tag))
            flt.append("[%s][%s]overlay=(W-w)/2:%d:enable='between(t,%.2f,%.2f)'[v%d]"
                       % (cur, tag, py, row["t0"], row["t1"], idx))
        cur = "v%d" % idx
        idx += 1
    if ass:
        flt.append("[%s]ass=%s[vout]" % (cur, _esc(ass)))
        cur = "vout"
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"] + inputs + [
        "-filter_complex", ";".join(flt), "-map", "[%s]" % cur, "-map", "0:a?",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(p)]
    code, log = media.run(cmd)
    if code != 0:
        raise RuntimeError("渲染失败：\n" + log[-1500:])
    return p
