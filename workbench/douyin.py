#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖音链接解析 + 无水印下载（不需要 yt-dlp / cookie）。

路径：v.douyin.com 短链 → 302 到 iesdouyin 分享页（SSR） → 页面里带
      video.play_addr.url_list → 把 /playwm/ 换成 /play/ 就是无水印源 → 跟随 302 落 MP4
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


def _get(url: str, timeout: int = 25, referer: str = "") -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA_MOBILE,
        "Accept": "*/*",
        "Referer": referer or "https://www.douyin.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.geturl()


def resolve(share_url: str) -> dict:
    """短链或完整链接 → {aweme_id, title, author, duration, play_url, cover}"""
    html, final_url = _get(share_url)
    text = html.decode("utf-8", "replace")

    m = re.search(r"/share/video/(\d{15,25})", final_url) or re.search(r"/video/(\d{15,25})", text)
    if not m:
        # 极少数情况直接 302 到带 aweme_id 的地址
        m = re.search(r"aweme_id=(\d{15,25})", final_url)
    aweme_id = m.group(1) if m else ""

    info = {"aweme_id": aweme_id, "share_url": share_url, "final_url": final_url,
            "title": "", "author": "", "duration": 0.0, "cover": "", "play_url": ""}

    d = re.search(r'"desc":"((?:[^"\\]|\\.)*)"', text)
    if d:
        info["title"] = json.loads('"%s"' % d.group(1))
    a = re.search(r'"nickname":"((?:[^"\\]|\\.)*)"', text)
    if a:
        info["author"] = json.loads('"%s"' % a.group(1))
    durs = [int(x) for x in re.findall(r'"duration":(\d+)', text)]
    if durs:
        ms = max(durs)
        info["duration"] = round(ms / 1000.0 if ms > 1000 else float(ms), 3)

    # 播放地址：优先 play_addr.url_list
    play = re.search(r'"play_addr":\{[^}]*?"url_list":\["((?:[^"\\]|\\.)*?)"', text)
    if play:
        url = play.group(1).replace("\\u002F", "/").replace("\\/", "/")
        info["play_url"] = url.replace("/playwm/", "/play/")
    cover = re.search(r'"cover":\{[^}]*?"url_list":\["((?:[^"\\]|\\.)*?)"', text)
    if cover:
        info["cover"] = cover.group(1).replace("\\u002F", "/").replace("\\/", "/")
    if not info["play_url"] and aweme_id:
        info["play_url"] = ("https://aweme.snssdk.com/aweme/v1/play/?line=0&ratio=1080p&video_id=%s"
                            % aweme_id)
    return info


def download(play_url: str, out: str | Path, timeout: int = 300) -> Path:
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(play_url, headers={
        "User-Agent": UA_MOBILE, "Referer": "https://www.douyin.com/", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r, p.open("wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    if p.stat().st_size < 50_000:
        raise RuntimeError("下载太小，可能被风控：%s" % p.stat().st_size)
    return p


if __name__ == "__main__":
    import sys
    info = resolve(sys.argv[1])
    print(json.dumps(info, ensure_ascii=False, indent=1))
    if len(sys.argv) > 2:
        print("下载到：", download(info["play_url"], sys.argv[2]))
