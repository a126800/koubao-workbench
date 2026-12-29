#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tts_providers.py —— 配音后端适配层

谁合成的不重要，数字人只吃「一个音轨文件」。所以配音可以随便换：

  relay     你现有的 AI 站中转（OpenAI 风格 /v1/audio/speech）  ← 已实测通过
            · 预置音色：model=doubao-tts-3.0 / doubao-tts-2.0（火山豆包，72 个音色）
            · 克隆音色：先 POST /v1/audio/voices 建音色，再用 model=speech-2.8
  volc      火山引擎直连（openspeech.bytedance.com，需 appid + access_token）
  aliyun    阿里云百炼 DashScope（需百炼 API Key；qwen-tts / CosyVoice 声音复刻）
  rh        RunningHub 的 IndexTTS（原软件那套：随传随用参考音频，不用预注册音色）

用法：
  python tts_providers.py list                                   # 列后端 + 推荐音色
  python tts_providers.py synth --provider relay --text "测试一下" --out a.mp3
  python tts_providers.py synth --provider relay --voice multi_female_tuanzi_v3_uranus_bigtts \
         --text "大家好" --out b.mp3
  python tts_providers.py clone --ref 我的声音.mp3 --name my_voice --consent
  python tts_providers.py synth --provider aliyun --text "测试" --out c.wav

环境变量：AI_KEY / VOLC_APPID / VOLC_TOKEN / DASHSCOPE_KEY / RH_KEY
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable

AI_BASE = os.environ.get("AI_BASE", "https://245190.token6688.com")


class TTSError(RuntimeError):
    pass


def _post(url: str, *, key: str = "", json_body=None, raw=None, ctype="", timeout=180,
          extra_headers: dict | None = None) -> tuple[int, bytes]:
    headers = {"Accept": "application/json", "User-Agent": "tts-providers/1.0"}
    if key:
        headers["Authorization"] = "Bearer " + key.strip()
    if extra_headers:
        headers.update(extra_headers)
    data = raw
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    elif raw is not None and ctype:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return getattr(r, "status", 200), r.read() or b""
    except urllib.error.HTTPError as e:
        body = (e.read() or b"")[:600]
        raise TTSError("HTTP %s：%s" % (e.code, body.decode("utf-8", "replace"))) from None
    except urllib.error.URLError as e:
        raise TTSError("连接失败：%s" % e.reason) from None


def _get(url: str, key: str = "", timeout: int = 60) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _multipart(fields: dict, files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    b = "----tts" + uuid.uuid4().hex
    buf = bytearray()
    for k, v in fields.items():
        buf += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode()
    for name, fn, data, ct in files:
        buf += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                "Content-Type: %s\r\n\r\n" % (b, name, fn, ct)).encode()
        buf += data + b"\r\n"
    buf += ("--%s--\r\n" % b).encode()
    return bytes(buf), "multipart/form-data; boundary=%s" % b


# ---------------------------------------------------------------- 后端

class Base:
    name = "base"

    def synth(self, text: str, out: str | Path, voice: str = "", **kw) -> Path:
        raise NotImplementedError


class RelayTTS(Base):
    """AI 站中转：OpenAI 风格 /v1/audio/speech，实测可用。"""
    name = "relay"

    PRESET = {
        "multi_female_tuanzi_v3_uranus_bigtts": "团子 3.0（女·口播）",
        "multi_male_taocheng_v3_uranus_bigtts": "小天 3.0（男）",
        "multi_male_m191_v3_uranus_bigtts": "云舟 3.0（男）",
        "multi_female_zhixingnv_v3_uranus_bigtts": "知性女声 3.0",
        "multi_female_xinlingjitang_v3_uranus_bigtts": "心灵鸡汤 3.0",
        "multi_male_jamie_v3_uranus_bigtts": "Jamie 3.0（男）",
    }

    def __init__(self, key: str = "", base: str = AI_BASE):
        self.key = key or os.environ.get("AI_KEY", "")
        self.base = base.rstrip("/")
        if not self.key:
            raise TTSError("缺 AI_KEY")

    def synth(self, text: str, out: str | Path, voice: str = "", *, model: str = "doubao-tts-3.0",
              fmt: str = "mp3", speed: float | None = None, timeout: int = 300, **_) -> Path:
        voice = voice or "multi_female_tuanzi_v3_uranus_bigtts"
        body = {"model": model, "input": text, "voice": voice, "response_format": fmt}
        if speed:
            body["speed"] = speed
        st, body_bytes = _post(self.base + "/v1/audio/speech", key=self.key, json_body=body, timeout=timeout)
        if not body_bytes[:4] in (b"RIFF", b"ID3\x03", b"ID3\x04", b"OggS", b"fLaC") and body_bytes[:2] != b"\xff\xfb":
            raise TTSError("返回不是音频：" + body_bytes[:200].decode("utf-8", "replace"))
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body_bytes)
        return p

    def clone(self, ref_audio: str | Path, name: str, *, model: str = "speech-2.8",
              consent: bool = False, timeout: int = 300,
              on_progress: Callable[[int, str], None] | None = None) -> str:
        """建克隆音色 → 返回 voice id（可用于 model=speech-2.8 的 voice）。

        consent=True 表示你确认这句话：「这个声音是我本人的，或我已获得声音所有者许可」。
        """
        if not consent:
            raise TTSError("创建克隆音色需要确认声音归属：调用时传 consent=True"
                           "（对应接口的 consent_agreed=true + consent_statement_version=voice-v1）")
        p = Path(ref_audio)
        raw, ct = _multipart({"model": model, "name": name,
                              "consent_agreed": "true", "consent_statement_version": "voice-v1"},
                             [("file", p.name, p.read_bytes(), "audio/mpeg")])
        st, body = _post(self.base + "/v1/audio/voices", key=self.key, raw=raw, ctype=ct, timeout=timeout)
        try:
            d = json.loads(body.decode())
        except Exception:
            raise TTSError("创建音色返回异常：" + body[:300].decode("utf-8", "replace"))
        tid = d.get("task_id") or d.get("id") or (d.get("data") or {}).get("task_id")
        if not tid:
            if d.get("voice_id") or d.get("voice"):
                return d.get("voice_id") or d.get("voice")
            raise TTSError("创建音色未返回 task_id：" + json.dumps(d, ensure_ascii=False)[:300])
        t0 = time.monotonic()
        while True:
            q = _get("%s/v1/tasks/%s" % (self.base, tid), self.key)
            if on_progress:
                on_progress(int(time.monotonic() - t0), str(q.get("status")))
            vid = q.get("voice_id") or (q.get("result") or {}).get("voice_id") or (q.get("result") or {}).get("id")
            st2 = str(q.get("status") or "").lower()
            if vid:
                return vid
            if st2 in ("failed", "error", "cancelled"):
                raise TTSError("音色创建失败：" + json.dumps(q, ensure_ascii=False)[:300])
            if time.monotonic() - t0 > timeout:
                raise TTSError("音色创建超时：task=%s" % tid)
            time.sleep(3)


class VolcengineTTS(Base):
    """火山引擎直连（openspeech v1 HTTP）。需要 appid + access_token，用控制台的值。"""
    name = "volc"
    URL = "https://openspeech.bytedance.com/api/v1/tts"

    def __init__(self, appid: str = "", token: str = "", cluster: str = "volcano_tts"):
        self.appid = appid or os.environ.get("VOLC_APPID", "")
        self.token = token or os.environ.get("VOLC_TOKEN", "")
        self.cluster = cluster
        if not (self.appid and self.token):
            raise TTSError("缺 VOLC_APPID / VOLC_TOKEN")

    def synth(self, text: str, out: str | Path, voice: str = "", *, encoding: str = "mp3",
              speed: float = 1.0, timeout: int = 120, **_) -> Path:
        body = {"app": {"appid": self.appid, "token": self.token, "cluster": self.cluster},
                "user": {"uid": "koubao"},
                "audio": {"voice_type": voice or "BV700_streaming", "encoding": encoding,
                          "speed_ratio": speed, "rate": 24000},
                "request": {"reqid": uuid.uuid4().hex, "text": text, "operation": "query"}}
        st, raw = _post(self.URL, json_body=body, timeout=timeout,
                        extra_headers={"Authorization": "Bearer;" + self.token})
        d = json.loads(raw.decode("utf-8", "replace"))
        if d.get("code") != 3000 or not d.get("data"):
            raise TTSError("火山返回失败：%s" % json.dumps(d, ensure_ascii=False)[:300])
        import base64
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(base64.b64decode(d["data"]))
        return p


class AliyunTTS(Base):
    """阿里云百炼 DashScope（qwen-tts 一类）。需要百炼 API Key。

    注意：CosyVoice 声音复刻要先在百炼控制台/接口创建音色，拿到 voice 参数再用。
    """
    name = "aliyun"
    URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"

    def __init__(self, key: str = "", model: str = "qwen-tts"):
        self.key = key or os.environ.get("DASHSCOPE_KEY", "")
        self.model = model
        if not self.key:
            raise TTSError("缺 DASHSCOPE_KEY")

    def synth(self, text: str, out: str | Path, voice: str = "", *, timeout: int = 180, **_) -> Path:
        body = {"model": self.model, "input": {"text": text, "voice": voice or "Cherry"}}
        st, raw = _post(self.URL, key=self.key, json_body=body, timeout=timeout)
        d = json.loads(raw.decode("utf-8", "replace"))
        url = ((d.get("output") or {}).get("audio") or {}).get("url")
        if not url:
            raise TTSError("阿里云返回没带音频地址：%s" % json.dumps(d, ensure_ascii=False)[:300])
        with urllib.request.urlopen(url, timeout=120) as r:
            data = r.read()
        p = Path(out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p


class RunningHubTTS(Base):
    """原软件那套：IndexTTS 声音克隆，上传参考音频即用，不用预注册音色。"""
    name = "rh"

    def __init__(self, key: str = ""):
        import dh_client as C
        self.C = C
        self.key = key or os.environ.get("RH_KEY", "")
        if not self.key:
            raise TTSError("缺 RH_KEY")

    def synth(self, text: str, out: str | Path, voice: str = "", *, ref_audio: str = "",
              app_key: str = "tts", on_progress=None, **_) -> Path:
        if not ref_audio:
            raise TTSError("RunningHub 后端需要 ref_audio（参考音频路径）")
        rh = self.C.RunningHub(self.key)
        return rh.tts(text, ref_audio, out, app_key=app_key, on_progress=on_progress)

    @property
    def needs_ref_audio(self) -> bool:
        return True


def get(name: str) -> Base:
    n = (name or "relay").lower()
    if n in ("relay", "aihub", "站"):
        return RelayTTS()
    if n in ("volc", "volcano", "火山"):
        return VolcengineTTS()
    if n in ("aliyun", "dashscope", "阿里"):
        return AliyunTTS()
    if n in ("rh", "runninghub"):
        return RunningHubTTS()
    raise TTSError("未知后端：%s（relay/volc/aliyun/rh）" % name)


# ---------------------------------------------------------------- CLI

def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, args = argv[1], {}
    i = 2
    while i < len(argv):
        if argv[i].startswith("--"):
            k = argv[i][2:]
            v = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("--") else "1"
            args[k] = v
            i += 2
        else:
            i += 1
    try:
        if cmd == "list":
            print("可用后端：relay(实测可用) / volc / aliyun / rh")
            print("\nrelay 预置音色（doubao-tts-3.0，共 72 个，常用）：")
            for k, v in RelayTTS.PRESET.items():
                print("  %-46s %s" % (k, v))
            print("\n克隆：voice-clone 建音色 → speech-2.8 用")
            return 0
        if cmd == "synth":
            b = get(args.get("provider", "relay"))
            kw = {}
            if isinstance(b, RelayTTS):
                kw["model"] = args.get("model", "doubao-tts-3.0")
            if isinstance(b, RunningHubTTS):
                kw["ref_audio"] = args.get("ref", "")
            p = b.synth(args["text"], args.get("out", "out.mp3"), args.get("voice", ""), **kw)
            print("完成：", p, p.stat().st_size, "bytes")
            return 0
        if cmd == "clone":
            b = RelayTTS()
            vid = b.clone(args["ref"], args.get("name", "my_voice"),
                          consent=args.get("consent") == "1",
                          on_progress=lambda s, st: print("  %ss %s" % (s, st)))
            print("音色 id：", vid)
            print("用法：--provider relay --model speech-2.8 --voice", vid)
            return 0
    except TTSError as e:
        print("[错误]", e)
        return 1
    print("未知命令")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv))
