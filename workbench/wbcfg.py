#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地设置：配音 / 数字人 / 密钥。存在 data/settings.json（不进网络）。"""
from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).parent / "data"
CFG = DATA / "settings.json"

VOICES = {
    "multi_female_tuanzi_v3_uranus_bigtts": "团子 3.0（女 · 口播）",
    "multi_male_taocheng_v3_uranus_bigtts": "小天 3.0（男）",
    "multi_male_m191_v3_uranus_bigtts": "云舟 3.0（男）",
    "multi_female_zhixingnv_v3_uranus_bigtts": "知性女声 3.0",
    "multi_female_xinlingjitang_v3_uranus_bigtts": "心灵鸡汤 3.0",
    "multi_male_jamie_v3_uranus_bigtts": "Jamie 3.0（男）",
}

MOTIONS = {
    "small": "动作幅度 偏小（旧默认）",
    "medium_small": "动作幅度 偏中小（推荐）",
    "medium": "动作幅度 偏中（workflow）",
    "large": "动作幅度 偏大（workflow）",
}

DEFAULTS = {
    "ai_key": "",
    "rh_key": "",
    "voice": "multi_female_tuanzi_v3_uranus_bigtts",
    "speed": 1.0,
    "motion": "medium_small",
    "avatar": "",
    "tts_engine": "relay",
    "cloned": [],          # [{id,name,created}] 克隆出来的音色
}


def load() -> dict:
    d = dict(DEFAULTS)
    try:
        d.update(json.loads(CFG.read_text(encoding="utf-8")))
    except Exception:
        pass
    return d


def save(d: dict) -> dict:
    cur = load()
    for k in DEFAULTS:
        if k in d:
            cur[k] = d[k]
    DATA.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
    return cur


def mask(k: str) -> str:
    k = (k or "").strip()
    if not k:
        return ""
    return k[:8] + "…" + k[-4:] if len(k) > 16 else k[:3] + "…"


def public() -> dict:
    d = load()
    return {"ai_key": mask(d["ai_key"]), "rh_key": mask(d["rh_key"]),
            "ai_set": bool(d["ai_key"]), "rh_set": bool(d["rh_key"]),
            "voice": d["voice"], "speed": d["speed"], "motion": d["motion"],
            "avatar": d["avatar"], "tts_engine": d["tts_engine"],
            "cloned": d.get("cloned") or [],
            "voices": VOICES, "motions": MOTIONS}


def add_cloned(vid: str, name: str) -> None:
    d = load()
    lst = [c for c in (d.get("cloned") or []) if c.get("id") != vid]
    lst.append({"id": vid, "name": name})
    save({"cloned": lst})


def voice_model(voice: str) -> str:
    """克隆音色要用 speech-2.8；内置音色用 doubao-tts-3.0。"""
    for c in (load().get("cloned") or []):
        if c.get("id") == voice:
            return "speech-2.8"
    return "doubao-tts-3.0"
