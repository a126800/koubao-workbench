#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
爆款口播工作台 —— 抖音链接进，成品视频出

  python wb.py ingest  https://v.douyin.com/xxxx/          # 下载 + 拆文案 + 抠素材入库
  python wb.py library                                      # 看两个库
  python wb.py rewrite 1 --n 3                              # 二创出 3 条爆款文案
  python wb.py plan    1 --main 主轨.mp4 --srt 字幕.srt      # 只算匹配，不出片
  python wb.py render  1 --main 主轨.mp4 --srt 字幕.srt \
                       --ratio 9:16 --quality 1080p --out 成片.mp4
  python wb.py matrix  1 --main 主轨.mp4 --srt 字幕.srt      # 一次出 3 比例 × 2 画质

素材 ↔ 文案的对应关系来自「同一时间点上原片在说什么」：抽出的每一帧/每一段视频，
它自己的标签就是那一刻的口播文字，所以换个文案也能按关键词匹配上。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import douyin
import media
import store
import studio

DATA = HERE / "data"
SRC = DATA / "src"
IMG = DATA / "img"
CLIP = DATA / "clip"
OUT = DATA / "out"


# ---------------------------------------------------------------- AI 站

def _ai():
    import dh_client as C
    key = os.environ.get("AI_KEY", "")
    if not key:
        try:
            import wbcfg
            key = wbcfg.load().get("ai_key", "")
        except Exception:
            pass
    if not key:
        raise SystemExit("缺 AI_KEY（AI 站令牌，用来做转写/二创）")
    return C.AIHub(key)


# ---------------------------------------------------------------- 词级 → 句子

def sentences_from_words(words: list[dict], max_len: float = 7.0) -> list[dict]:
    items, buf, start = [], [], None
    for w in words:
        if start is None:
            start = w["start"]
        buf.append(w)
        tail = w.get("word", "")[-1:]
        if tail in "。！？!?，,；;" or (w["end"] - start) >= max_len:
            items.append({"start": round(start, 2), "end": round(w["end"], 2),
                          "text": "".join(x["word"] for x in buf)})
            buf, start = [], None
    if buf:
        items.append({"start": round(start, 2), "end": round(buf[-1]["end"], 2),
                      "text": "".join(x["word"] for x in buf)})
    return items


def sentences_from_text(text: str, cps: float = 5.2) -> list[dict]:
    parts = [p for p in re.split(r"(?<=[。！？!?；;\n])", text) if p.strip()]
    items, t = [], 0.0
    for p in parts:
        dur = max(1.0, len(re.sub(r"\s", "", p)) / cps)
        items.append({"start": round(t, 2), "end": round(t + dur, 2), "text": p.strip()})
        t += dur
    return items


def to_simplified(words: list[dict]) -> list[dict]:
    """whisper 出简体不稳定，本地统一转一遍（繁→简）。"""
    try:
        import zhconv
    except Exception:
        return words
    for w in words:
        if w.get("word"):
            w["word"] = zhconv.convert(w["word"], "zh-cn")
    return words


def srt_items(path: str | Path) -> list[dict]:
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    out = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        m = re.search(r"(\d+):(\d+):([\d,\.]+)\s*-->\s*(\d+):(\d+):([\d,\.]+)", block)
        if not m:
            continue
        a = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3).replace(",", "."))
        b = int(m.group(4)) * 3600 + int(m.group(5)) * 60 + float(m.group(6).replace(",", "."))
        lines = [l for l in block.splitlines() if l.strip() and "-->" not in l and not l.strip().isdigit()]
        out.append({"start": round(a, 2), "end": round(b, 2), "text": "".join(lines)})
    return out


# ---------------------------------------------------------------- ingest

def cmd_ingest(args: dict) -> int:
    url = args.get("url") or ""
    if not url.startswith("http"):
        url = args.get("_") or ""
    if not url.startswith("http"):
        raise SystemExit("用法：wb.py ingest <抖音链接>")
    print("[1/6] 解析链接 ...", flush=True)
    info = douyin.resolve(url)
    aid = info["aweme_id"] or str(int(time.time()))
    print("      %s / %s / %.1fs" % (info["author"], info["title"], info["duration"]))

    src = SRC / ("%s.mp4" % aid)
    if not src.exists():
        print("[2/6] 下载无水印 MP4 ...", flush=True)
        douyin.download(info["play_url"], src)
    print("      ->", src.name, "%.1f MB" % (src.stat().st_size / 1048576))
    meta = media.probe(src)
    print("      %dx%d %.2fs %sfps" % (meta["width"], meta["height"], meta["duration"], meta["fps"]))

    print("[3/6] 提取口播文案 ...", flush=True)
    wav = media.extract_audio(src, DATA / "audio" / ("%s.wav" % aid))
    words: list[dict] = []
    text = ""
    cache = DATA / "audio" / ("%s.words.json" % aid)
    if cache.exists():
        words = to_simplified(json.loads(cache.read_text(encoding="utf-8")))
        text = "".join(w["word"] for w in words)
        print("      命中转写缓存 · %d 字" % len(text))
    elif not args.get("no-asr"):
        try:
            words = to_simplified(_ai().transcribe_words(wav))
            text = "".join(w["word"] for w in words)
            print("      词级 %d 个 / %d 字" % (len(words), len(text)))
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            print("      [!] 转写失败：", e)
    with store.conn() as c:
        row = c.execute("SELECT id FROM scripts WHERE aweme_id=? AND kind='source' ORDER BY id LIMIT 1",
                        (aid,)).fetchone()
    if row:
        sid = row["id"]
        with store.conn() as c:
            c.execute("UPDATE scripts SET text=?, words=?, duration=?, tags=? WHERE id=?",
                      (text or info["title"], json.dumps(words, ensure_ascii=False),
                       meta["duration"], " ".join(sorted(studio.keywords(text)))[:2000], sid))
    else:
        sid = store.add_script(text=text or info["title"], aweme_id=aid, source_url=url,
                               author=info["author"], title=info["title"], words=words,
                               duration=meta["duration"],
                               tags=" ".join(sorted(studio.keywords(text)))[:2000])
    print("      文案入库 id=%d" % sid)

    print("[4/6] 找画中画（插入的截图 / 录屏）...", flush=True)
    pip_segs: list[dict] = []
    if not args.get("no-pip"):
        try:
            import pipdet
            pip_segs = pipdet.detect(src)
        except Exception as e:
            print("      [!] 画中画检测失败：", e)
    print("      画中画段落 %d 个" % len(pip_segs))

    print("[5/6] 抠素材 ...", flush=True)
    max_clips = int(args.get("max-clips", 10))
    n_img = n_clip = 0
    if pip_segs:
        for i, s in enumerate(pip_segs):
            t0, t1 = s["t0"], s["t1"]
            x, y, rw, rh = s["rect"]
            # 手机截图/录屏基本是竖的或方的；横长条多半是误检
            if not (0.42 <= (rw / max(1e-6, rh)) <= 1.05):
                continue
            px, py = 0.04, 0.025
            nx, ny = max(0.0, x - px), max(0.0, y - py)
            rr = [nx, ny, min(1.0, x + rw + px) - nx, min(1.0, y + rh + py) - ny]
            mid = round((t0 + t1) / 2, 2)
            tag = "".join(w["word"] for w in words if t0 <= w["start"] < t1)[:300]
            ip = IMG / aid / ("pip_%03d_%.2fs.jpg" % (i, mid))
            if not ip.exists():
                pipdet.crop_image(src, mid, rr, ip)
            dh = media.dhash(ip)
            if dh and store.asset_exists(dh):
                continue
            pinfo = media.probe(ip)
            store.add_asset(kind="image", path=str(ip), source=str(src), aweme_id=aid,
                            t0=t0, t1=t1, width=pinfo.get("width", 0), height=pinfo.get("height", 0),
                            dhash=dh, tags=tag)
            n_img += 1
            if n_clip < max_clips and (t1 - t0) >= 1.5:
                cp = CLIP / aid / ("pip_%03d_%.1f-%.1f.mp4" % (i, t0, t1))
                if not cp.exists():
                    pipdet.crop_clip(src, t0, t1, rr, cp)
                store.add_asset(kind="clip", path=str(cp), source=str(src), aweme_id=aid,
                                t0=t0, t1=t1, width=pinfo.get("width", 0), height=pinfo.get("height", 0),
                                dhash="", tags=tag)
                n_clip += 1
    else:
        print("      没检测到画中画，退回整帧切镜")
        cuts = [0.0] + media.scene_cuts(src, float(args.get("scene", 0.3))) + [meta["duration"]]
        cuts = sorted(set(round(c, 2) for c in cuts))
        segs = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1) if cuts[i + 1] - cuts[i] > 0.8]
        if len(segs) < 12:
            sub = []
            for (a, b) in segs:
                n = max(1, round((b - a) / 6.0))
                step = (b - a) / n
                for k in range(n):
                    sub.append((round(a + k * step, 2), round(a + (k + 1) * step, 2)))
            segs = [(x, y) for (x, y) in sub if y - x >= 1.0]
        print("      %d 段" % len(segs))
        for i, (t0, t1) in enumerate(segs):
            mid = round((t0 + t1) / 2, 2)
            tag = "".join(w["word"] for w in words if t0 <= w["start"] < t1)[:300]
            ip = IMG / aid / ("%03d_%.2fs.jpg" % (i, mid))
            if not ip.exists():
                media.grab_frame(src, mid, ip)
            dh = media.dhash(ip)
            if dh and store.asset_exists(dh):
                continue
            store.add_asset(kind="image", path=str(ip), source=str(src), aweme_id=aid,
                            t0=t0, t1=t1, width=meta["width"], height=meta["height"],
                            dhash=dh, tags=tag)
            n_img += 1
            if n_clip < max_clips and (t1 - t0) >= 2.0:
                cp = CLIP / aid / ("%03d_%.1f-%.1f.mp4" % (i, t0, t1))
                if not cp.exists():
                    media.cut_clip(src, t0, t1, cp)
                store.add_asset(kind="clip", path=str(cp), source=str(src), aweme_id=aid,
                                t0=t0, t1=t1, width=meta["width"], height=meta["height"],
                                dhash="", tags=tag)
                n_clip += 1
    print("      新增图片 %d / 视频 %d" % (n_img, n_clip))

    print("[6/6] 完成", flush=True)
    print(json.dumps(store.stats(), ensure_ascii=False, indent=1))
    return 0


# ---------------------------------------------------------------- rewrite

REWRITE_PROMPT = """你是抖音口播爆款编剧。把参考文案二创成一条全新的口播稿。

要求：
1. 保留原稿的「信息骨架」（几个省钱/拉新要点、每点的操作步骤），但换开场钩子、换说法、换例子。
2. 全篇口语，短句，能一口气念完；不要小标题、不要 markdown、不要 emoji。
3. 开头 8 个字内要有钩子（痛点/数字/反差），结尾一句行动号召。
4. 字数 {chars} 字左右（口播约 5.2 字/秒）。
5. 只用中文标点；数字用阿拉伯数字，方便字幕高亮。
6. 不写承诺收益、不写医疗/投资建议。

参考文案：
{src}

只输出口播正文，不要任何解释。"""


def cmd_rewrite(args: dict) -> int:
    sid = int(args["id"])
    src = store.get_script(sid)
    if not src:
        raise SystemExit("没有这条文案：%d" % sid)
    n = int(args.get("n", 3))
    chars = int(args.get("chars", 520))
    ai = _ai()
    model = args.get("model", "claude-sonnet-5-5")
    print("二创 %d 条（%s，约 %d 字）..." % (n, model, chars), flush=True)
    out = []
    for i in range(n):
        prompt = REWRITE_PROMPT.format(chars=chars, src=src["text"][:3000])
        if i:
            prompt += "\n第 %d 版：换一个完全不同的开场结构和例子。" % (i + 1)
        try:
            text = ai.chat([{"role": "user", "content": prompt}], model=model, temperature=0.9)
        except Exception as e:
            print("  [!] 第 %d 条失败：%s" % (i + 1, e))
            continue
        text = re.sub(r"^```.*|```$", "", text, flags=re.S).strip()
        rid = store.add_script(text=text, aweme_id=src.get("aweme_id", ""),
                               source_url=src.get("source_url", ""), author=src.get("author", ""),
                               title="二创 #%d <- %d" % (i + 1, sid), duration=len(text) / 5.2,
                               tags=" ".join(sorted(studio.keywords(text)))[:2000],
                               kind="rewrite", parent_id=sid)
        print("  #%d id=%d %d 字：%s" % (i + 1, rid, len(text), text[:46].replace("\n", " ")))
        out.append({"id": rid, "text": text})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / ("rewrite_%d.json" % sid)).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    return 0


# ---------------------------------------------------------------- plan / render

def _items(args: dict, script: dict | None) -> list[dict]:
    if args.get("srt"):
        return srt_items(args["srt"])
    if script and script.get("words"):
        return sentences_from_words(script["words"])
    if script and script.get("text"):
        return sentences_from_text(script["text"])
    raise SystemExit("需要 --srt 或者一条带文案/词级数据的 script")


def _prepare(args: dict):
    sid = int(args["id"]) if str(args.get("id", "")).isdigit() else 0
    script = store.get_script(sid) if sid else None
    items = _items(args, script)
    assets = store.all_assets()
    if not assets:
        raise SystemExit("素材库是空的，先 ingest 一条抖音链接")
    edl = studio.match(items, assets,
                       prefer=args.get("prefer", "image"),
                       max_inserts=int(args.get("max-inserts", 12)),
                       min_gap=float(args.get("min-gap", 2.5)),
                       min_score=float(args.get("min-score", 0.15)))
    return items, assets, edl


def cmd_plan(args: dict) -> int:
    items, assets, edl = _prepare(args)
    print("素材库 %d 个 / 句子 %d 句 / 命中插播 %d 处" % (len(assets), len(items), len(edl)))
    for r in edl:
        print("  %6.2f-%6.2f  %-4s score=%.2f  %-28s <- %s"
              % (r["t0"], r["t1"], r["mode"], r["score"],
                 Path(r["path"]).name, r["text"][:18]))
    return 0


def cmd_render(args: dict) -> int:
    items, assets, edl = _prepare(args)
    ratio = args.get("ratio", "9:16")
    quality = args.get("quality", "1080p")
    size = studio.target_size(ratio, quality)
    main = args.get("main")
    if not main:
        raise SystemExit("需要 --main（数字人主轨或任意口播视频）")
    if not Path(main).exists():
        raise SystemExit("找不到主轨：" + main)
    tag = "%s_%s" % (ratio.replace(":", "x"), quality)
    OUT.mkdir(parents=True, exist_ok=True)
    ass = studio.build_ass(items, OUT / ("sub_%s_%s.ass" % (args.get("id", "x"), tag)), size)
    out = Path(args.get("out") or (OUT / ("final_%s_%s.mp4" % (args.get("id", "x"), tag))))
    print("合成 %s %dx%d，插播 %d 处 ..." % (ratio, size[0], size[1], len(edl)), flush=True)
    t0 = time.time()
    p = studio.render(main, out, size=size, edl=edl, ass=ass,
                      crf=int(args.get("crf", 20)), preset=args.get("preset", "medium"))
    if str(args.get("id", "")).isdigit():
        store.save_edl(int(args["id"]), edl)
    print("完成：%s（%.1fs，%.1f MB）" % (p, time.time() - t0, p.stat().st_size / 1048576))
    return 0


def cmd_matrix(args: dict) -> int:
    ok = []
    for ratio in ("9:16", "3:4", "16:9"):
        for quality in ("1080p", "1k"):
            a = dict(args)
            a["ratio"], a["quality"] = ratio, quality
            a["out"] = str(OUT / ("final_%s_%s_%s.mp4"
                                  % (args.get("id", "x"), ratio.replace(":", "x"), quality)))
            try:
                cmd_render(a)
                ok.append(a["out"])
            except Exception as e:
                print("  [!] %s %s 失败：%s" % (ratio, quality, e))
    print("\n共出片 %d 条：" % len(ok))
    for p in ok:
        print("  ", p)
    return 0


def cmd_library(args: dict) -> int:
    print(json.dumps(store.stats(), ensure_ascii=False, indent=1))
    print("\n--- 文案库 ---")
    for r in store.list_scripts(limit=20):
        print("  #%-3d %-8s %-40s %s" % (r["id"], r["kind"], (r["title"] or "")[:40], r["t"][:34]))
    print("\n--- 素材库（前 15）---")
    for a in store.all_assets()[:15]:
        print("  %-5s %-30s tags=%s" % (a["kind"], Path(a["path"]).name, (a["tags"] or "")[:36]))
    return 0


COMMANDS = {"ingest": cmd_ingest, "rewrite": cmd_rewrite, "plan": cmd_plan,
            "render": cmd_render, "matrix": cmd_matrix, "library": cmd_library}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[1]
    args: dict = {}
    i = 2
    while i < len(argv):
        a = argv[i]
        if a.startswith("--"):
            k = a[2:]
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                args[k] = argv[i + 1]
                i += 2
            else:
                args[k] = "1"
                i += 1
        else:
            if "id" not in args and a.isdigit():
                args["id"] = a
            args["_"] = a
            i += 1
    fn = COMMANDS.get(cmd)
    if not fn:
        print("未知命令：" + cmd)
        return 2
    return fn(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
