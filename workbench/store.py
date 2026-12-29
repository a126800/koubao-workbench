#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SQLite 库：爆款文案库 + 素材库 + EDL。零依赖。"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
DB = DATA / "wb.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS scripts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  aweme_id TEXT, source_url TEXT, author TEXT, title TEXT,
  text TEXT NOT NULL, words TEXT, duration REAL,
  tags TEXT, kind TEXT DEFAULT 'source',        -- source=原片 / rewrite=二创
  parent_id INTEGER, created_at REAL
);
CREATE TABLE IF NOT EXISTS assets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT,                                    -- image / clip
  path TEXT NOT NULL, source TEXT, aweme_id TEXT,
  t0 REAL, t1 REAL, width INTEGER, height INTEGER,
  dhash TEXT, tags TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS edl(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  script_id INTEGER, asset_id INTEGER,
  t0 REAL, t1 REAL, mode TEXT, score REAL
);
CREATE INDEX IF NOT EXISTS idx_assets_tags ON assets(tags);
CREATE INDEX IF NOT EXISTS idx_scripts_kind ON scripts(kind);
"""


def conn() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def add_script(*, text: str, aweme_id: str = "", source_url: str = "", author: str = "",
               title: str = "", words=None, duration: float = 0.0, tags: str = "",
               kind: str = "source", parent_id: int | None = None) -> int:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO scripts(aweme_id,source_url,author,title,text,words,duration,tags,kind,parent_id,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (aweme_id, source_url, author, title, text,
             json.dumps(words or [], ensure_ascii=False), duration, tags, kind, parent_id, time.time()))
        return cur.lastrowid


def add_asset(*, kind: str, path: str, source: str = "", aweme_id: str = "", t0: float = 0.0,
              t1: float = 0.0, width: int = 0, height: int = 0, dhash: str = "", tags: str = "") -> int:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO assets(kind,path,source,aweme_id,t0,t1,width,height,dhash,tags,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (kind, path, source, aweme_id, t0, t1, width, height, dhash, tags, time.time()))
        return cur.lastrowid


def get_script(sid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM scripts WHERE id=?", (sid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["words"] = json.loads(d.get("words") or "[]")
    return d


def list_scripts(kind: str = "", limit: int = 30) -> list[dict]:
    q = "SELECT id,author,title,kind,parent_id,duration,substr(text,1,40) t,created_at FROM scripts"
    args: list = []
    if kind:
        q += " WHERE kind=?"
        args.append(kind)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with conn() as c:
        return [dict(r) for r in c.execute(q, args)]


def all_assets(kind: str = "") -> list[dict]:
    q = "SELECT * FROM assets"
    args: list = []
    if kind:
        q += " WHERE kind=?"
        args.append(kind)
    with conn() as c:
        return [dict(r) for r in c.execute(q, args)]


def asset_exists(dhash: str) -> bool:
    if not dhash:
        return False
    with conn() as c:
        return c.execute("SELECT 1 FROM assets WHERE dhash=? LIMIT 1", (dhash,)).fetchone() is not None


def save_edl(script_id: int, rows: list[dict]) -> None:
    with conn() as c:
        c.execute("DELETE FROM edl WHERE script_id=?", (script_id,))
        c.executemany(
            "INSERT INTO edl(script_id,asset_id,t0,t1,mode,score) VALUES(?,?,?,?,?,?)",
            [(script_id, r["asset_id"], r["t0"], r["t1"], r["mode"], r["score"]) for r in rows])


def delete_script(sid: int) -> bool:
    with conn() as c:
        r = c.execute("SELECT 1 FROM scripts WHERE id=?", (sid,)).fetchone()
        if not r:
            return False
        c.execute("DELETE FROM edl WHERE script_id=?", (sid,))
        c.execute("UPDATE scripts SET parent_id=NULL WHERE parent_id=?", (sid,))
        c.execute("DELETE FROM scripts WHERE id=?", (sid,))
        return True


def delete_asset(aid: int) -> str | None:
    """删素材记录，返回被删的文件路径（不存在返回 None）。"""
    with conn() as c:
        r = c.execute("SELECT path FROM assets WHERE id=?", (aid,)).fetchone()
        if not r:
            return None
        c.execute("DELETE FROM edl WHERE asset_id=?", (aid,))
        c.execute("DELETE FROM assets WHERE id=?", (aid,))
    return r["path"]


def assets_of(aweme_id: str) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM assets WHERE aweme_id=?", (aweme_id,))]


def stats() -> dict:
    with conn() as c:
        return {
            "scripts": c.execute("SELECT COUNT(*) n FROM scripts").fetchone()["n"],
            "rewrites": c.execute("SELECT COUNT(*) n FROM scripts WHERE kind='rewrite'").fetchone()["n"],
            "images": c.execute("SELECT COUNT(*) n FROM assets WHERE kind='image'").fetchone()["n"],
            "clips": c.execute("SELECT COUNT(*) n FROM assets WHERE kind='clip'").fetchone()["n"],
            "db": str(DB),
        }
