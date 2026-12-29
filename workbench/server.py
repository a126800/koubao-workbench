#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工作台本地服务：给 UI 提供 API（stdlib，无第三方依赖）。

    python server.py            # http://127.0.0.1:17950
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import store
import studio

DATA = HERE / "data"
UI = HERE / "ui"
OUT = DATA / "out"
HOST = os.environ.get("WB_HOST", "127.0.0.1")
PORT = int(os.environ.get("WB_PORT", "17950"))

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


def _job(kind: str, fn) -> str:
    jid = uuid.uuid4().hex[:10]
    with LOCK:
        JOBS[jid] = {"id": jid, "kind": kind, "status": "running", "t0": time.time(),
                     "log": [], "result": None, "error": None}

    def log(msg: str):
        with LOCK:
            JOBS[jid]["log"].append("[%s] %s" % (time.strftime("%H:%M:%S"), msg))
            if len(JOBS[jid]["log"]) > 200:
                JOBS[jid]["log"] = JOBS[jid]["log"][-200:]

    def runner():
        try:
            res = fn(log)
            with LOCK:
                JOBS[jid].update(status="done", result=res, elapsed=round(time.time() - JOBS[jid]["t0"], 1))
        except Exception as e:
            with LOCK:
                JOBS[jid].update(status="failed", error="%s: %s" % (type(e).__name__, e),
                                 trace=traceback.format_exc()[-1500:],
                                 elapsed=round(time.time() - JOBS[jid]["t0"], 1))
    threading.Thread(target=runner, daemon=True).start()
    return jid


def _main_track() -> Path | None:
    for cand in (DATA / "main.mp4", OUT / "main.mp4"):
        if cand.exists():
            return cand
    inout = sorted(OUT.glob("*.mp4"))
    return inout[0] if inout else None


def _items(args: dict):
    import wb
    sid = int(args.get("id") or 0)
    script = store.get_script(sid) if sid else None
    srt = args.get("srt")
    if srt:
        return wb.srt_items(srt)
    default_srt = DATA / "main.srt"
    if default_srt.exists():
        # 主轨自带字幕时，时间轴以主轨为准（比脚本的时间戳更准）
        return wb.srt_items(default_srt)
    if script and script.get("words"):
        return wb.sentences_from_words(script["words"])
    if script and script.get("text"):
        return wb.sentences_from_text(script["text"])
    return []


def _unlink(path: str | None):
    """只删 data 目录里的文件，防手滑。"""
    try:
        p = Path(path).resolve()
        p.relative_to(DATA.resolve())
        if p.is_file():
            p.unlink()
    except Exception:
        pass


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---------------- helpers
    def _send(self, obj, code=200, ctype="application/json; charset=utf-8"):
        body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _file(self, path: Path, ctype: str = ""):
        if not path.exists() or not path.is_file():
            return self._send({"error": "not found"}, 404)
        mt = ctype or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        size = path.stat().st_size
        range_h = self.headers.get("Range")
        start, end = 0, size - 1
        if range_h:
            m = re.match(r"bytes=(\d*)-(\d*)", range_h)
            if m:
                start = int(m.group(1) or 0)
                end = int(m.group(2) or size - 1)
        length = max(0, end - start + 1)
        self.send_response(206 if range_h else 200)
        self.send_header("Content-Type", mt)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store, must-revalidate")
        if range_h:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        with path.open("rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 16, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def _safe(self, p: str) -> Path | None:
        try:
            path = Path(p).resolve()
            path.relative_to(DATA.resolve())
            return path
        except Exception:
            return None

    # ---------------- routes
    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = u.path
        if p in ("/", "/index.html"):
            return self._file(UI / "index.html", "text/html; charset=utf-8")
        if p.startswith("/ui/"):
            return self._file(UI / p[4:])
        if p == "/api/stats":
            d = store.stats()
            d["main"] = str(_main_track() or "")
            d["jobs"] = [{"id": k, "kind": v["kind"], "status": v["status"]} for k, v in JOBS.items()][-8:]
            return self._send(d)
        if p == "/api/scripts":
            return self._send(store.list_scripts(kind=q.get("kind", ""), limit=int(q.get("limit", 50))))
        if p == "/api/latest":
            files = sorted(OUT.glob("final_*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True) if OUT.exists() else []
            if not files:
                return self._send({})
            f = files[0]
            poster = f.with_suffix(".jpg")
            return self._send({"file": f.name, "url": "/api/output/" + f.name,
                               "poster": ("/api/output/" + poster.name) if poster.exists() else "",
                               "mtime": f.stat().st_mtime})
        if p.startswith("/api/script/"):
            sid = int(p.rsplit("/", 1)[-1])
            s = store.get_script(sid)
            if not s:
                return self._send({"error": "not found"}, 404)
            import wb
            items = wb.sentences_from_words(s["words"]) if s.get("words") else wb.sentences_from_text(s["text"])
            s["items"] = items
            return self._send(s)
        if p == "/api/assets":
            kind = q.get("kind", "")
            rows = store.all_assets(kind)
            for r in rows[:400]:
                r["url"] = "/api/asset/%d/file" % r["id"]
            return self._send(rows)
        if re.match(r"^/api/asset/\d+/file$", p):
            aid = int(p.split("/")[3])
            with store.conn() as c:
                r = c.execute("SELECT path FROM assets WHERE id=?", (aid,)).fetchone()
            if not r:
                return self._send({"error": "not found"}, 404)
            return self._file(Path(r["path"]))
        if p.startswith("/api/output/"):
            name = p.split("/")[-1]
            return self._file(OUT / name)
        if p == "/api/jobs":
            with LOCK:
                return self._send(list(JOBS.values())[-20:])
        if p.startswith("/api/jobs/"):
            jid = p.rsplit("/", 1)[-1]
            with LOCK:
                j = JOBS.get(jid)
            return self._send(j or {"error": "not found"}, 200 if j else 404)
        if p == "/api/plan":
            try:
                sid = int(q.get("id") or 0)
            except Exception:
                sid = 0
            items = _items({"id": sid or None, "srt": q.get("srt")})
            assets = store.all_assets()
            edl = studio.match(items, assets, max_inserts=int(q.get("max", 12)),
                               min_gap=float(q.get("gap", 2.5)))
            return self._send({"items": len(items), "edl": edl})
        if p == "/api/settings":
            import wbcfg
            return self._send(wbcfg.public())
        if p == "/api/avatars":
            ad = DATA / "avatars"
            ad.mkdir(parents=True, exist_ok=True)
            return self._send([{"name": f.name, "path": str(f), "url": "/api/avatar/" + f.name}
                               for f in sorted(ad.glob("*")) if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")])
        if p.startswith("/api/avatar/"):
            return self._file(DATA / "avatars" / p.rsplit("/", 1)[-1])
        if p.startswith("/api/audio/"):
            name = p.rsplit("/", 1)[-1]
            return self._file(DATA / "audio" / name, "audio/mpeg")
        return self._send({"error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path).path
        body = self._body()

        if p == "/api/ingest":
            url = (body.get("url") or "").strip()
            if not url.startswith("http"):
                return self._send({"error": "请填抖音链接"}, 400)

            def job(log):
                os.environ.setdefault("AI_KEY", body.get("ai_key") or os.environ.get("AI_KEY", ""))
                import wb
                wb_args = {"url": url, "max-clips": str(body.get("max_clips") or 10)}
                # 复用 CLI 逻辑，但把输出接进日志
                import contextlib
                import io
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    wb.cmd_ingest(wb_args)
                for line in buf.getvalue().splitlines():
                    log(line)
                return store.stats()
            return self._send({"job_id": _job("ingest", job)})

        if p == "/api/rewrite":
            sid = int(body.get("id") or 0)
            n = int(body.get("n") or 3)
            chars = int(body.get("chars") or 520)
            if not sid:
                return self._send({"error": "先选一条文案"}, 400)

            def job(log):
                os.environ.setdefault("AI_KEY", body.get("ai_key") or os.environ.get("AI_KEY", ""))
                import wb, io, contextlib
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    wb.cmd_rewrite({"id": str(sid), "n": str(n), "chars": str(chars),
                                    "model": body.get("model") or "claude-sonnet-5-5"})
                for line in buf.getvalue().splitlines():
                    log(line)
                return store.list_scripts(kind="rewrite", limit=10)
            return self._send({"job_id": _job("rewrite", job)})

        if p == "/api/render":
            sid = int(body.get("id") or 0)
            ratio = body.get("ratio") or "9:16"
            quality = body.get("quality") or "1080p"
            main = body.get("main") or ""
            srt = body.get("srt") or ""
            if not main:
                mt = _main_track()
                if not mt:
                    return self._send({"error": "没有主轨：先在右侧填数字人主轨路径"}, 400)
                main = str(mt)
            if not Path(main).exists():
                return self._send({"error": "主轨不存在：%s" % main}, 400)

            def job(log):
                items = _items({"id": sid or None, "srt": srt})
                if not items:
                    raise RuntimeError("拿不到字幕/句子")
                assets = store.all_assets()
                edl = studio.match(items, assets, max_inserts=int(body.get("max") or 12))
                size = studio.target_size(ratio, quality)
                OUT.mkdir(parents=True, exist_ok=True)
                ass = studio.build_ass(items, OUT / ("sub_%s_%s.ass" % (sid, ratio.replace(":", "x"))), size)
                name = "final_%s_%s_%s.mp4" % (sid, ratio.replace(":", "x"), quality)
                log("合成 %s %dx%d · 插播 %d 处" % (ratio, size[0], size[1], len(edl)))
                outfile = studio.render(main, OUT / name, size=size, edl=edl, ass=ass,
                                        crf=int(body.get("crf") or 20),
                                        preset=body.get("preset") or "veryfast")
                # 抽一帧当海报，UI 直接显示
                import media as _m
                _m.run([_m.ffmpeg(), "-y", "-v", "error", "-ss", "2", "-i", str(outfile),
                        "-frames:v", "1", str(outfile.with_suffix(".jpg"))])
                if sid:
                    store.save_edl(sid, edl)
                log("完成 " + name)
                return {"file": name, "url": "/api/output/" + name,
                        "poster": "/api/output/" + outfile.with_suffix(".jpg").name,
                        "size": size, "inserts": len(edl)}
            return self._send({"job_id": _job("render", job)})

        if p == "/api/matrix":
            sid = int(body.get("id") or 0)
            mt = body.get("main") or str(_main_track() or "")
            srt = body.get("srt") or ""

            def job(log):
                out = []
                for ratio in ("9:16", "3:4", "16:9"):
                    for quality in ("1080p", "1k"):
                        items = _items({"id": sid or None, "srt": srt})
                        edl = studio.match(items, store.all_assets(),
                                           max_inserts=int(body.get("max") or 12))
                        size = studio.target_size(ratio, quality)
                        ass = studio.build_ass(items, OUT / ("sub_%s_%s_%s.ass"
                                                             % (sid, ratio.replace(":", "x"), quality)), size)
                        name = "final_%s_%s_%s.mp4" % (sid, ratio.replace(":", "x"), quality)
                        log("出片 %s %s ..." % (ratio, quality))
                        studio.render(mt, OUT / name, size=size, edl=edl, ass=ass)
                        out.append({"file": name, "url": "/api/output/" + name, "ratio": ratio,
                                    "quality": quality})
                return out
            return self._send({"job_id": _job("matrix", job)})

        if p == "/api/settings":
            import wbcfg
            wbcfg.save(body or {})
            return self._send(wbcfg.public())

        if p == "/api/settings/test":
            import wbcfg
            import dh_client as C
            cfg = wbcfg.load()
            out: dict = {}
            if cfg.get("ai_key"):
                try:
                    b = C.AIHub(cfg["ai_key"]).balance()
                    out["ai"] = {"ok": True, "balance": b}
                except Exception as e:
                    out["ai"] = {"ok": False, "error": str(e)[:200]}
            else:
                out["ai"] = {"ok": False, "error": "未填写 AI 站 key"}
            if cfg.get("rh_key"):
                try:
                    acc = C.RunningHub(cfg["rh_key"]).account()
                    out["rh"] = {"ok": True, "coins": acc.get("coins"), "point": acc.get("point"),
                                 "money": acc.get("money")}
                except Exception as e:
                    out["rh"] = {"ok": False, "error": str(e)[:200]}
            else:
                out["rh"] = {"ok": False, "error": "未填写 RunningHub key"}
            return self._send(out)

        if p == "/api/avatar":
            import base64
            import wbcfg
            name = re.sub(r"[^\w.\-]", "_", body.get("name") or ("avatar_%d.jpg" % int(time.time())))
            if not re.search(r"\.(jpg|jpeg|png|webp)$", name, re.I):
                name += ".jpg"
            ad = DATA / "avatars"
            ad.mkdir(parents=True, exist_ok=True)
            raw = body.get("data") or ""
            if "," in raw:
                raw = raw.split(",", 1)[1]
            (ad / name).write_bytes(base64.b64decode(raw))
            wbcfg.save({"avatar": str(ad / name)})
            return self._send({"path": str(ad / name), "url": "/api/avatar/" + name})

        if p == "/api/produce":
            sid = int(body.get("id") or 0)
            ratio = body.get("ratio") or "9:16"
            quality = body.get("quality") or "1080p"

            def job(log):
                import wbcfg
                import wb as _wb
                import dh_client as C
                import tts_providers as TP
                import media as _m
                cfg = wbcfg.load()
                script = store.get_script(sid) if sid else None
                if not script:
                    raise RuntimeError("没有这条文案：%s" % sid)
                if not cfg.get("ai_key"):
                    raise RuntimeError("先在右侧「配音 / 数字人」填 AI 站 key（配音需要）")
                if not cfg.get("rh_key"):
                    raise RuntimeError("先在右侧「配音 / 数字人」填 RunningHub key（数字人需要）")
                avatar = cfg.get("avatar") or ""
                if not avatar or not Path(avatar).exists():
                    raise RuntimeError("先上传一张数字人形象图")
                text = (script.get("text") or "").strip()
                if not text:
                    raise RuntimeError("文案是空的")
                ts = time.strftime("%m%d%H%M%S")
                log("① 配音 · %s · 语速 %s" % (wbcfg.VOICES.get(cfg["voice"], cfg["voice"]), cfg.get("speed")))
                tts = TP.RelayTTS(cfg["ai_key"])
                audio = tts.synth(text, DATA / "audio" / ("tts_%d_%s.mp3" % (sid, ts)),
                                  voice=cfg["voice"], speed=float(cfg.get("speed") or 0) or None,
                                  model=wbcfg.voice_model(cfg["voice"]))
                log("   -> %s %.1f KB" % (audio.name, audio.stat().st_size / 1024))
                try:
                    words = _wb.to_simplified(C.AIHub(cfg["ai_key"]).transcribe_words(audio))
                    items = _wb.sentences_from_words(words)
                    log("② 词级时间戳 %d 词 / %d 句" % (len(words), len(items)))
                except Exception as e:
                    dur = float((_m.probe(audio) or {}).get("duration") or (len(text) / 5.2))
                    items = _wb.sentences_from_text(text, cps=max(1.0, len(text) / max(1.0, dur)))
                    log("② 时间戳失败，按字数估算：" + str(e)[:80])
                log("③ 数字人对口型（%s，约 4~6 分钟）..." % cfg.get("motion"))
                rh = C.RunningHub(cfg["rh_key"])
                last = {"t": 0}

                def prog(sec, st):
                    if sec - last["t"] >= 20:
                        last["t"] = sec
                        log("   云端 %ss %s" % (sec, st))
                main = rh.avatar(avatar, audio, OUT / ("main_%d_%s.mp4" % (sid, ts)),
                                 app_key=cfg.get("motion") or "medium_small", on_progress=prog)
                log("   -> %s %.1f MB" % (main.name, main.stat().st_size / 1e6))
                edl = studio.match(items, store.all_assets(), max_inserts=int(body.get("max") or 12))
                size = studio.target_size(ratio, quality)
                ass = studio.build_ass(items, OUT / ("sub_%d_%s_%s.ass"
                                                     % (sid, ratio.replace(":", "x"), quality)), size)
                name = "final_%d_%s_%s.mp4" % (sid, ratio.replace(":", "x"), quality)
                log("④ 合成 %s %dx%d · 插播 %d 处" % (ratio, size[0], size[1], len(edl)))
                outfile = studio.render(main, OUT / name, size=size, edl=edl, ass=ass,
                                        crf=20, preset="veryfast")
                _m.run([_m.ffmpeg(), "-y", "-v", "error", "-ss", "2", "-i", str(outfile),
                        "-frames:v", "1", str(outfile.with_suffix(".jpg"))])
                store.save_edl(sid, edl)
                return {"file": name, "url": "/api/output/" + name,
                        "poster": "/api/output/" + outfile.with_suffix(".jpg").name,
                        "size": size, "inserts": len(edl)}
            return self._send({"job_id": _job("produce", job)})

        if p == "/api/tts_preview":
            import wbcfg
            import tts_providers as TP
            import media as _m
            cfg = wbcfg.load()
            if not cfg.get("ai_key"):
                return self._send({"error": "先在右侧填 AI 站 key"}, 400)
            voice = body.get("voice") or cfg["voice"]
            speed = float(body.get("speed") or cfg.get("speed") or 1.0)
            text = (body.get("text") or "大家好，今天教你一个真正能省钱的小技巧，看完记得点个关注。").strip()
            out = DATA / "audio" / ("preview_%d.mp3" % int(time.time() * 1000))
            try:
                TP.RelayTTS(cfg["ai_key"]).synth(text, out, voice=voice, speed=speed,
                                                 model=wbcfg.voice_model(voice))
            except Exception as e:
                return self._send({"error": "试听失败：" + str(e)[:200]}, 500)
            return self._send({"url": "/api/audio/" + out.name, "duration": _m.probe(out).get("duration", 0)})

        if p == "/api/voice_clone":
            import base64
            import wbcfg
            name = (body.get("name") or "").strip()[:24] or ("我的音色%d" % int(time.time()) % 1000)
            if not body.get("consent"):
                return self._send({"error": "需要先勾选授权确认：这段声音是我本人的，或我已获得声音所有者许可"}, 400)
            raw = body.get("data") or ""
            if "," in raw:
                raw = raw.split(",", 1)[1]
            ext = re.sub(r"[^\w.]", "", (body.get("filename") or "ref.mp3").rsplit(".", 1)[-1])[:5] or "mp3"
            ref = DATA / "audio" / ("ref_%d.%s" % (int(time.time()), ext))
            ref.write_bytes(base64.b64decode(raw))

            def job(log):
                import wbcfg
                import tts_providers as TP
                cfg = wbcfg.load()
                if not cfg.get("ai_key"):
                    raise RuntimeError("先在右侧填 AI 站 key")
                log("上传参考音频 %s（%.1f KB）..." % (ref.name, ref.stat().st_size / 1024))
                t0 = time.time()
                vid = TP.RelayTTS(cfg["ai_key"]).clone(
                    ref, name, model="speech-2.8", consent=True,
                    on_progress=lambda s, st: log("  克隆中 %ss %s" % (s, st)) if s % 10 == 0 else None)
                wbcfg.add_cloned(vid, name)
                log("克隆完成，voice_id=%s" % vid)
                return {"voice_id": vid, "name": name, "elapsed": round(time.time() - t0, 1)}
            return self._send({"job_id": _job("clone", job)})

        return self._send({"error": "not found"}, 404)

    def do_DELETE(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = u.path
        m = re.match(r"^/api/script/(\d+)$", p)
        if m:
            sid = int(m.group(1))
            s = store.get_script(sid)
            if not s:
                return self._send({"error": "not found"}, 404)
            removed = 0
            if q.get("with_assets") == "1" and s.get("aweme_id"):
                for a in store.assets_of(s["aweme_id"]):
                    path = store.delete_asset(a["id"])
                    _unlink(path)
                    removed += 1
            store.delete_script(sid)
            return self._send({"ok": True, "removed_assets": removed})
        m = re.match(r"^/api/asset/(\d+)$", p)
        if m:
            aid = int(m.group(1))
            path = store.delete_asset(aid)
            if path is None:
                return self._send({"error": "not found"}, 404)
            _unlink(path)
            return self._send({"ok": True})
        return self._send({"error": "not found"}, 404)


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    print("工作台：http://%s:%d/" % (HOST, PORT))
    class _Srv(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass          # 浏览器预连接断开不刷屏
    _Srv((HOST, PORT), H).serve_forever()
