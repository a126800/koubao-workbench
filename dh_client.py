#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数字人 / 语音 云端能力 SDK
=========================
逆向还原自《AI数字人剪辑成片批量系统 v1.0》（作者：猫深沉），
接口契约通过运行时抓包逐条验证（2026-12-29）。

两条链路：
  1) RunningHub  https://www.runninghub.cn     —— 数字人对口型(ai_app / workflow)、声音克隆 TTS
  2) AI 站        https://<你的中转域名>        —— 生图(gpt-image-2.5-flare)、whisper 词级时间戳、LLM 写版式

纯标准库，无第三方依赖。仅 STT 前置需要本机 ffmpeg。

命令行：
  python dh_client.py balance                       # 看两个平台余额
  python dh_client.py tts     --text "文案" --ref ref.mp3 --out o.mp3
  python dh_client.py avatar  --image p.png --audio a.mp3 --out v.mp4
  python dh_client.py stt     --audio a.mp3
  python dh_client.py image   --image p.png --prompt "改背景" --out p2.png
  python dh_client.py apps                          # 列出所有可用接口
"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Callable, Iterable, Sequence

# ---------------------------------------------------------------- 常量

RH_BASE = os.environ.get("RH_BASE", "https://www.runninghub.cn")
AI_BASE = os.environ.get("AI_BASE", "https://245190.token6688.com")

RH_KEY_ENV = "RH_KEY"      # RunningHub APIKEY（32 位十六进制）
AI_KEY_ENV = "AI_KEY"      # AI 站 sk-omni-... 令牌

DEFAULT_INSTANCE = "plus"          # plus = 48G 显存；default = 24G（该数字人工作流易 OOM）
DEFAULT_TTS_APP = "tts"
DEFAULT_AVATAR_APP = "digital_human_medium_small_a"
DEFAULT_IMAGE_MODEL = "gpt-image-2.5-flare"
DEFAULT_CHAT_MODEL = "claude-sonnet-5-5"
DEFAULT_STT_MODEL = "whisper-1"

SUCCESS_STATES = {"SUCCESS", "SUCCEED", "SUCCEEDED", "FINISH", "FINISHED", "COMPLETED", "DONE", "COMPLETE"}
FAIL_STATES = {"FAIL", "FAILED", "ERROR", "CANCELED", "CANCELLED", "TIMEOUT"}

# RunningHub AI App / Workflow 注册表。
# nodes 里 input 字段含义：
#   text              -> 这一路的输入是文案
#   reference_audio   -> 这一路的输入是参考音频（声音克隆）
#   audio             -> 这一路的输入是配好的音轨（数字人对口型）
#   reference_image   -> 这一路的输入是人像图
#   default           -> 固定值（情感词 / 分辨率 / 帧率 / 提示词）
APPS: dict[str, dict] = {
    # ---------------- 语音 / 声音克隆 ----------------
    "tts": {"kind": "tts", "type": "ai_app", "app_id": "2006238665671974913",
            "name": "音频 A · IndexTTS V2 带情绪克隆（默认）",
            "nodes": [{"nodeId": "5", "fieldName": "value", "input": "text"},
                      {"nodeId": "4", "fieldName": "audio", "input": "reference_audio"}]},
    "tts_b": {"kind": "tts", "type": "ai_app", "app_id": "1971253068945932290",
              "name": "音频 B · 音频克隆接口",
              "nodes": [{"nodeId": "46", "fieldName": "audio", "input": "reference_audio"},
                        {"nodeId": "49", "fieldName": "text", "input": "text"}]},
    "tts_c": {"kind": "tts", "type": "ai_app", "app_id": "1965684535247650818",
              "name": "音频 C · 克隆 + 情感（固定「自然的」）",
              "nodes": [{"nodeId": "9", "fieldName": "audio", "input": "reference_audio"},
                        {"nodeId": "6", "fieldName": "text", "input": "text"},
                        {"nodeId": "17", "fieldName": "text", "default": "自然的"}]},
    "tts_d": {"kind": "tts", "type": "ai_app", "app_id": "1901525187215663106",
              "name": "音频 D · IndexTTS2（节点实测有效）",
              "nodes": [{"nodeId": "13", "fieldName": "audio", "input": "reference_audio"},
                        {"nodeId": "16", "fieldName": "text", "input": "text"}]},
    "tts_e": {"kind": "tts", "type": "ai_app", "app_id": "2042451671699165185",
              "name": "音频 E · 学习音频 + 文字",
              "nodes": [{"nodeId": "2", "fieldName": "audio", "input": "reference_audio"},
                        {"nodeId": "4", "fieldName": "value", "input": "text"}]},
    "tts_f": {"kind": "tts", "type": "ai_app", "app_id": "2108167048638582785",
              "name": "音频 F · IndexTTS2 多声线口播",
              "nodes": [{"nodeId": "64", "fieldName": "audio", "input": "reference_audio"},
                        {"nodeId": "26", "fieldName": "value", "input": "text"}]},
    "tts_g": {"kind": "tts", "type": "ai_app", "app_id": "2077594728551510018",
              "name": "音频 G · 文本内容 + 参考音色",
              "nodes": [{"nodeId": "3", "fieldName": "text", "input": "text"},
                        {"nodeId": "20", "fieldName": "audio", "input": "reference_audio"}]},
    "tts_h": {"kind": "tts", "type": "ai_app", "app_id": "2076970099931697153",
              "name": "音频 H · 参考音频 + prompt 文案",
              "nodes": [{"nodeId": "46", "fieldName": "audio", "input": "reference_audio"},
                        {"nodeId": "47", "fieldName": "prompt", "input": "text"}]},

    # ---------------- 数字人对口型（InfiniTetalk 一类工作流） ----------------
    "digital_human_small": {"kind": "avatar", "type": "ai_app", "app_id": "2075943009702731777",
                            "name": "视频 · 动作幅度偏小 A（旧系统默认）", "nodes": [],
                            "_nodes": [{"nodeId": "180", "fieldName": "image", "input": "reference_image"},
                                       {"nodeId": "6", "fieldName": "audio", "input": "audio"}]},
    "digital_human_small_b": {"kind": "avatar", "type": "ai_app", "app_id": "2080183083915108353",
                              "name": "视频 · 动作幅度偏小 B"},
    "digital_human_small_c": {"kind": "avatar", "type": "ai_app", "app_id": "2078847591189667841",
                              "name": "视频 · 动作幅度偏小 C"},
    "digital_human_small_d": {"kind": "avatar", "type": "ai_app", "app_id": "2079478851536777217",
                              "name": "视频 · 动作幅度偏小 D"},
    "digital_human_small_e": {"kind": "avatar", "type": "ai_app", "app_id": "2079637835744894978",
                              "name": "视频 · 动作幅度偏小 E"},
    "digital_human_medium_small_a": {"kind": "avatar", "type": "ai_app", "app_id": "2079612419088928770",
                                     "name": "视频 · 动作幅度偏中小 A（默认，实测稳定）"},
    "digital_human_medium_small_b": {"kind": "avatar", "type": "ai_app", "app_id": "2080166410617184257",
                                     "name": "视频 · 动作幅度偏中小 B"},
    "digital_human_medium_small_c": {"kind": "avatar", "type": "ai_app", "app_id": "2077302359335723009",
                                     "name": "视频 · 动作幅度偏中小 C"},
    "digital_human_medium_b": {"kind": "avatar", "type": "ai_app", "app_id": "2080350626017538049",
                               "name": "视频 · 动作幅度偏中 B（节点文档确认）"},
    "digital_human_medium": {"kind": "avatar", "type": "workflow", "workflow_id": "2080562016149921794",
                             "name": "视频 · 动作幅度偏中 A（Workflow，带提示词/帧率/种子）"},
    "digital_human_large": {"kind": "avatar", "type": "workflow", "workflow_id": "2080224682384642050",
                            "name": "视频 · 动作幅度偏大（Workflow，带提示词/帧率/种子）"},
}

AVATAR_NODES = [{"nodeId": "180", "fieldName": "image", "input": "reference_image"},
                {"nodeId": "6", "fieldName": "audio", "input": "audio"}]

WF_NODES = [{"nodeId": "284", "fieldName": "image", "input": "reference_image"},
            {"nodeId": "125", "fieldName": "audio", "input": "audio"},
            {"nodeId": "314", "fieldName": "prompt", "input": "prompt",
             "default": "上半身近景，温柔女生，小幅克制动作，表情柔和浅笑，手部动作小幅度，神态轻快生活化。|"},
            {"nodeId": "312", "fieldName": "value", "input": "resolution", "default": "832"},
            {"nodeId": "341", "fieldName": "frame_rate", "input": "frame_rate", "default": "25"},
            {"nodeId": "128", "fieldName": "seed", "input": "seed", "default": "__random_seed__"}]

# 动作幅度 → 接口（对着抖音口播/讲解的用法给的别名）
MOTION_PRESETS = {
    "small": "digital_human_small",              # 偏小：坐着讲、几乎不挥手
    "small_b": "digital_human_small_b",
    "small_c": "digital_human_small_c",
    "small_d": "digital_human_small_d",
    "small_e": "digital_human_small_e",
    "medium_small": "digital_human_medium_small_a",   # 偏中小：最适合口播（默认）
    "medium_small_b": "digital_human_medium_small_b",
    "medium_small_c": "digital_human_medium_small_c",
    "medium_b": "digital_human_medium_b",
    "medium": "digital_human_medium",            # 偏中（workflow，可写动作提示词）
    "large": "digital_human_large",              # 偏大（workflow，可写动作提示词）
}

# 底图二创提示词（原程序 9:16 口播封面用，可直接复用）
PORTRAIT_PROMPT = (
    "基于参考图做轻度二次创作。严格保持：人物身份、五官比例、发型发色、年龄感、主体姿态、构图位置与人物在画面中的占比，"
    "全部与原图一致。仅允许改变：背景环境的陈设与纹理细节、主光源方向与色温、整体色调氛围、材质微观纹理与景深强弱。"
    "不得新增或改动任何文字、字母、数字、水印、二维码或边框；不得出现面部扭曲、肢体畸变、多余手指或物体异常融合。"
    "输出一张自然真实、清晰锐利、适合 9:16 竖屏口播封面的单人正脸人像照片。"
)


class APIError(RuntimeError):
    """云端业务错误：带状态码与原始返回片段，便于排查。"""


# ---------------------------------------------------------------- HTTP 底座

def clean_key(key: str) -> str:
    k = (key or "").strip()
    if k.lower().startswith("bearer "):
        k = k[7:].strip()
    return k


def _multipart(fields: dict, files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    """fields: 普通字段；files: (字段名, 文件名, 内容, content-type)。"""
    boundary = "----broll" + uuid.uuid4().hex
    buf = bytearray()
    for k, v in fields.items():
        buf += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, k, v)).encode()
    for name, filename, data, ctype in files:
        buf += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                "Content-Type: %s\r\n\r\n" % (boundary, name, filename, ctype)).encode()
        buf += data + b"\r\n"
    buf += ("--%s--\r\n" % boundary).encode()
    return bytes(buf), "multipart/form-data; boundary=%s" % boundary


def http(method: str, url: str, *, key: str = "", json_body=None, raw_body: bytes | None = None,
         content_type: str = "", timeout: int = 60, max_bytes: int = 64 << 20) -> tuple[int, bytes]:
    """发一个请求，返回 (status, body)。非 2xx 抛 APIError。"""
    data = None
    headers = {"Accept": "application/json", "User-Agent": "dh-client/1.0"}
    k = clean_key(key)
    if k:
        headers["Authorization"] = "Bearer " + k
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw_body is not None:
        data = raw_body
        if content_type:
            headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read(max_bytes) or b""
    except urllib.error.HTTPError as e:
        snippet = (e.read(4096) or b"")[:400].decode("utf-8", "replace")
        raise APIError("%s %s -> HTTP %s：%s" % (method, url, e.code, snippet)) from None
    except urllib.error.URLError as e:
        raise APIError("%s %s 连接失败：%s" % (method, url, e.reason)) from None
    if status >= 400:
        raise APIError("%s %s -> HTTP %s：%s" % (method, url, status, body[:400].decode("utf-8", "replace")))
    return status, body


def _json(body: bytes) -> dict:
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:
        raise APIError("返回不是 JSON：" + body[:300].decode("utf-8", "replace")) from None


def _dig(obj, *keys, default=None):
    """在嵌套 dict/list 里找第一个命中的键（云端返回层级不稳定，做个兜底）。"""
    for k in keys:
        cur = obj
        ok = True
        for part in k.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            else:
                ok = False
                break
        if ok and cur not in (None, ""):
            return cur
    return default


def _status_of(obj) -> str:
    s = str(_dig(obj, "status", "taskStatus", "state", "data.status", "data.taskStatus",
                 "data.state", default="")).upper()
    return s


def _collect_urls(obj, out: list[str]) -> list[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("url", "fileUrl", "file_url", "outputUrl") and isinstance(v, str) and v.startswith("http"):
                out.append(v)
            elif isinstance(v, (dict, list)):
                _collect_urls(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_urls(v, out)
    return out


def pick_url(urls: Iterable[str], exts: Sequence[str]) -> str | None:
    lst = list(urls)
    for u in lst:
        low = u.split("?")[0].lower()
        if low.endswith(tuple(exts)):
            return u
    return lst[0] if lst else None


def sniff_audio_suffix(path: Path) -> str:
    """原程序踩过的坑：云端给的 .mp3 实际常是 FLAC，按魔数判定。"""
    head = path.open("rb").read(12)
    if head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return ".mp3"
    if head[:4] == b"fLaC":
        return ".flac"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return ".wav"
    if head[:4] == b"OggS":
        return ".ogg"
    if head[4:8] == b"ftyp":
        return ".m4a"
    return ".bin"


def to_wav_16k_mono(src: Path, dst: Path, ffmpeg: str | None = None) -> Path:
    exe = ffmpeg or shutil.which("ffmpeg") or "ffmpeg"
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not dst.exists():
        raise APIError("音频转 wav 失败：" + r.stderr.decode("utf-8", "replace")[:300])
    return dst


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


# ---------------------------------------------------------------- RunningHub

class RunningHub:
    """数字人 / TTS 侧。全部请求只认 Authorization: Bearer <APIKEY>。"""

    def __init__(self, key: str, base: str = RH_BASE):
        self.key = clean_key(key)
        self.base = base.rstrip("/")

    # -- 账号 --
    def account(self) -> dict:
        """四个口袋互不通用：remainPoint(积分) / remainCoins(RH币) / remainMoney(钱包) / apiType。"""
        _, body = http("POST", self.base + "/uc/openapi/accountStatus",
                       key=self.key, json_body={"apikey": self.key})
        d = _json(body)
        data = d.get("data") or d
        return {"coins": float(data.get("remainCoins") or 0),
                "point": float(data.get("remainPoint") or 0),
                "money": float(data.get("remainMoney") or 0),
                "api_type": str(data.get("apiType") or ""),
                "raw": d}

    def queue(self) -> dict:
        _, body = http("GET", self.base + "/openapi/v2/queue/status", key=self.key)
        return _json(body)

    # -- 上传 --
    def upload(self, path: str | Path) -> str:
        """上传本地媒体，返回云端 fileName（形如 api/xxxx.png），后续填进 nodeInfoList。"""
        p = Path(path)
        data = p.read_bytes()
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        raw, ct = _multipart({}, [("file", p.name, data, ctype)])
        _, body = http("POST", self.base + "/openapi/v2/media/upload/binary",
                       key=self.key, raw_body=raw, content_type=ct, timeout=180)
        d = _json(body)
        name = _dig(d, "fileName", "data.fileName", "data", "fileName")
        if not isinstance(name, str) or not name:
            raise APIError("上传未返回 fileName：" + body[:200].decode("utf-8", "replace"))
        return name

    # -- 提交 --
    def build_nodes(self, spec: dict, values: dict) -> list[dict]:
        nodes = spec.get("nodes") or (AVATAR_NODES if spec.get("kind") == "avatar" else [])
        if spec.get("type") == "workflow":
            nodes = WF_NODES
        out = []
        for n in nodes:
            src = n.get("input")
            val = values.get(src) if src else None
            if val in (None, ""):
                if "default" in n:
                    val = n["default"]        # 有默认值就当可选参数
                elif src:
                    raise APIError("缺少必填输入 %s（%s）" % (src, spec.get("name")))
                else:
                    val = ""
            if val == "__random_seed__":
                import random
                val = str(random.randint(10 ** 14, 10 ** 15 - 1))
            out.append({"nodeId": str(n["nodeId"]), "fieldName": n["fieldName"], "fieldValue": str(val)})
        return out

    def run(self, app_key: str = DEFAULT_AVATAR_APP, values: dict | None = None,
            instance_type: str = DEFAULT_INSTANCE, *, app_id: str = "", workflow_id: str = "",
            nodes: list[dict] | None = None) -> str:
        """提交任务，返回 taskId。

        values 的键对应节点的 input：reference_image / audio / text / reference_audio。
        """
        spec = APPS.get(app_key) if app_key else None
        if spec is None:
            if not (app_id or workflow_id):
                raise APIError("未知接口：" + str(app_key))
            spec = {"type": "ai_app" if app_id else "workflow",
                    "app_id": app_id, "workflow_id": workflow_id, "nodes": []}
        if nodes is None:
            nodes = self.build_nodes(spec, values or {})
        payload = {"nodeInfoList": nodes,
                   "instanceType": instance_type,
                   "usePersonalQueue": "false"}
        if spec.get("type") == "workflow":
            wid = workflow_id or spec.get("workflow_id")
            url = "%s/openapi/v2/run/workflow/%s" % (self.base, wid)
        else:
            aid = app_id or spec.get("app_id")
            url = "%s/openapi/v2/run/ai-app/%s" % (self.base, aid)
        _, body = http("POST", url, key=self.key, json_body=payload, timeout=120)
        d = _json(body)
        tid = _dig(d, "taskId", "task_id", "data.taskId", "data.task_id", "data")
        if not isinstance(tid, (str, int)) or not str(tid):
            raise APIError("任务提交失败（HTTP 200）：" + body[:300].decode("utf-8", "replace"))
        return str(tid)

    # -- 查询 / 轮询 --
    def query(self, task_id: str) -> dict:
        _, body = http("POST", self.base + "/openapi/v2/query",
                       key=self.key, json_body={"taskId": str(task_id)}, timeout=60)
        return _json(body)

    def wait(self, task_id: str, *, timeout: int = 2700, interval: int = 5,
             on_progress: Callable[[int, str], None] | None = None) -> dict:
        """轮询到终态。数字人一条 38s 成片实测 4~6 分钟，上限默认 45 分钟。"""
        t0 = time.monotonic()
        while True:
            d = self.query(task_id)
            st = _status_of(d)
            waited = int(time.monotonic() - t0)
            if on_progress:
                on_progress(waited, st or "unknown")
            if st in SUCCESS_STATES:
                return d
            if st in FAIL_STATES:
                raise APIError("云端任务失败（%s）：%s" % (st, json.dumps(d, ensure_ascii=False)[:400]))
            if waited >= timeout:
                raise APIError("云端任务轮询超时：taskId=%s（已等 %ss）" % (task_id, waited))
            time.sleep(interval)

    # -- 下载 --
    @staticmethod
    def download(url: str, save_path: str | Path, timeout: int = 600) -> Path:
        p = Path(save_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "dh-client/1.0"}),
                                    timeout=timeout) as r, p.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        return p

    def fetch_output(self, done: dict, save_path: str | Path, exts=(".mp4", ".mov", ".webm")) -> Path:
        urls = _collect_urls(done, [])
        url = pick_url(urls, exts)
        if not url:
            raise APIError("任务成功但没找到输出链接：" + json.dumps(done, ensure_ascii=False)[:400])
        return self.download(url, save_path)

    # -- 组合流程 --
    def tts(self, text: str, ref_audio: str | Path, out: str | Path,
            app_key: str = DEFAULT_TTS_APP, instance_type: str = DEFAULT_INSTANCE,
            on_progress: Callable[[int, str], None] | None = None) -> Path:
        """声音克隆 TTS：上传参考音频 -> 提交(文案+参考音) -> 轮询 -> 下载音轨。"""
        ref_name = self.upload(ref_audio)
        spec = APPS[app_key]
        values: dict = {}
        for n in spec.get("nodes", []):
            src = n.get("input")
            if src == "text":
                values["text"] = text
            elif src == "reference_audio":
                values["reference_audio"] = ref_name
        if not values:
            values = {"text": text, "reference_audio": ref_name}
        tid = self.run(app_key, values, instance_type)
        done = self.wait(tid, timeout=1800, on_progress=on_progress)
        p = self.fetch_output(done, out, exts=(".mp3", ".flac", ".wav", ".ogg", ".m4a"))
        # 按魔数纠正后缀（原程序遇到的 FLAC 冒充 .mp3）
        right = sniff_audio_suffix(p)
        if right not in (".bin",) and p.suffix.lower() != right:
            fixed = p.with_suffix(right)
            p.replace(fixed)
            return fixed
        return p

    def avatar(self, image: str | Path, audio: str | Path, out: str | Path,
               app_key: str = DEFAULT_AVATAR_APP, instance_type: str = DEFAULT_INSTANCE,
               prompt: str | None = None, frame_rate: int | None = None,
               resolution: str | int | None = None, seed: str | int | None = None,
               on_progress: Callable[[int, str], None] | None = None) -> Path:
        """数字人对口型：上传人像 + 音轨 -> 提交 -> 轮询 -> 下载 mp4。

        动作幅度靠 app_key 选（见 MOTION_PRESETS，11 档）；
        workflow 型的 medium / large 还能用 prompt 写动作、frame_rate 改帧率、
        resolution 改输出宽度（默认 832）、seed 复现同一条动作。
        """
        app_key = MOTION_PRESETS.get(app_key, app_key)
        img_name = self.upload(image)
        aud_name = self.upload(audio)
        values = {"reference_image": img_name, "audio": aud_name}
        if prompt is not None:
            values["prompt"] = prompt
        if frame_rate is not None:
            values["frame_rate"] = str(frame_rate)
        if resolution is not None:
            values["resolution"] = str(resolution)
        if seed is not None:
            values["seed"] = str(seed)
        tid = self.run(app_key, values, instance_type)
        done = self.wait(tid, timeout=2700, on_progress=on_progress)
        return self.fetch_output(done, out, exts=(".mp4", ".mov", ".webm"))


# ---------------------------------------------------------------- AI 站（OmniForge 中转）

class AIHub:
    """生图 / 词级时间戳 / LLM 侧。OpenAI 风格路径 + OmniForge 的模型运行时。"""

    def __init__(self, key: str, base: str = AI_BASE):
        self.key = clean_key(key)
        self.base = base.rstrip("/")

    def balance(self) -> dict:
        _, body = http("GET", self.base + "/v1/skills/balance", key=self.key, timeout=30)
        return _json(body)

    def models(self) -> list[str]:
        _, body = http("GET", self.base + "/v1/skills/models", key=self.key, timeout=30)
        d = _json(body)
        items = d.get("data") or d.get("models") or []
        return [m.get("id") if isinstance(m, dict) else str(m) for m in items]

    def chat(self, messages: list[dict], model: str = DEFAULT_CHAT_MODEL,
             temperature: float = 0.3, timeout: int = 120) -> str:
        _, body = http("POST", self.base + "/v1/chat/completions", key=self.key,
                       json_body={"model": model, "messages": messages,
                                  "temperature": temperature}, timeout=timeout)
        d = _json(body)
        try:
            return d["choices"][0]["message"]["content"]
        except Exception:
            raise APIError("chat 返回结构异常：" + body[:300].decode("utf-8", "replace")) from None

    def image_edit(self, image: str | Path, prompt: str, model: str = DEFAULT_IMAGE_MODEL,
                   aspect_ratio: str = "9:16", resolution: str = "1K", quality: str = "low",
                   timeout: int = 300) -> bytes:
        """底图二创。返回图片原始字节（自动兼容 b64 / url / 对话式三种返回）。"""
        p = Path(image)
        raw, ct = _multipart(
            {"model": model, "prompt": prompt, "n": "1", "aspect_ratio": aspect_ratio,
             "resolution": resolution, "quality": quality},
            [("image", p.name, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "image/png")])
        _, body = http("POST", self.base + "/v1/images/edits", key=self.key,
                       raw_body=raw, content_type=ct, timeout=timeout)
        return self._decode_image(body)

    @staticmethod
    def _decode_image(body: bytes) -> bytes:
        import base64
        if body[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff", b"GIF8", b"RIFF"):
            return body
        try:
            d = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            raise APIError("生图返回无法识别：" + body[:200].decode("utf-8", "replace")) from None
        b64 = _dig(d, "data.0.b64_json", "b64_json", "image", "images.0")
        if isinstance(b64, str) and b64:
            return base64.b64decode(b64.split(",")[-1])
        url = _dig(d, "data.0.url", "url")
        if isinstance(url, str) and url.startswith("http"):
            with urllib.request.urlopen(url, timeout=120) as r:
                return r.read()
        raise APIError("生图返回成功但未识别到图片：" + json.dumps(d, ensure_ascii=False)[:300])

    # -- 词级时间戳（字幕对齐用） --
    def upload_file(self, path: str | Path) -> str:
        """POST /v1/files -> 返回可直接引用的公网 url。"""
        p = Path(path)
        raw, ct = _multipart({}, [("file", p.name, p.read_bytes(),
                                   mimetypes.guess_type(p.name)[0] or "application/octet-stream")])
        _, body = http("POST", self.base + "/v1/files", key=self.key,
                       raw_body=raw, content_type=ct, timeout=180)
        d = _json(body)
        url = _dig(d, "url", "data.url")
        if not isinstance(url, str) or not url.startswith("http"):
            raise APIError("音频上传失败（HTTP 200）：" + body[:300].decode("utf-8", "replace"))
        return url

    def transcribe_words(self, audio: str | Path, model: str = DEFAULT_STT_MODEL,
                         language: str = "zh", timeout: int = 1800,
                         ffmpeg: str | None = None) -> list[dict]:
        """返回 [{"word","start","end"}]，可直接做逐字字幕。"""
        src = Path(audio)
        with tempfile.TemporaryDirectory(prefix="stt_") as td:
            wav = to_wav_16k_mono(src, Path(td) / "stt.wav", ffmpeg)
            dur = wav_duration(wav)
            url = self.upload_file(wav)
        payload = {"model_id": model, "modality": "audio", "operation": "transcribe",
                   "params": {"audios": [url], "audio_duration_sec": round(dur, 3),
                              "response_format": "verbose_json",
                              "timestamp_granularities": ["word"], "language": language}}
        _, body = http("POST", self.base + "/api/v1/model-runtime/invoke", key=self.key,
                       json_body=payload, timeout=120)
        d = _json(body)
        tid = _dig(d, "task_id", "data.task_id")
        if not tid:
            # 有的中转直接同步返回
            words = _dig(d, "result.transcription.words", "words")
            if words:
                return self._clean_words(words)
            raise APIError("转写提交未返回 task_id：" + body[:300].decode("utf-8", "replace"))
        t0 = time.monotonic()
        while True:
            _, qb = http("GET", "%s/v1/tasks/%s" % (self.base, tid), key=self.key, timeout=60)
            q = _json(qb)
            st = str(_dig(q, "status", default="")).lower()
            if st in ("failed", "error", "cancelled"):
                raise APIError("转写任务失败（%s）：%s" % (st, qb[:300].decode("utf-8", "replace")))
            words = _dig(q, "result.transcription.words", "transcription.words", "words")
            if words and (_dig(q, "is_final", default=False) or st in ("completed", "success")):
                return self._clean_words(words)
            if time.monotonic() - t0 > timeout:
                raise APIError("转写轮询超时：task_id=%s" % tid)
            time.sleep(3)

    @staticmethod
    def _clean_words(words) -> list[dict]:
        out = []
        for w in words or []:
            try:
                word = str(w.get("word") or w.get("text") or "").strip()
                start = float(w.get("start"))
                end = float(w.get("end"))
            except Exception:
                continue
            if word and end > start:
                out.append({"word": word, "start": round(start, 3), "end": round(end, 3)})
        return out


# ---------------------------------------------------------------- 便捷函数

def make(image: str | Path, audio: str | Path, out: str | Path, *, rh_key: str,
         app_key: str = DEFAULT_AVATAR_APP, instance_type: str = DEFAULT_INSTANCE,
         rh_base: str = RH_BASE) -> Path:
    """最小可用：一张人像 + 一段音轨 -> 数字人口播视频。"""
    return RunningHub(rh_key, rh_base).avatar(image, audio, out, app_key, instance_type)


def say(text: str, ref_audio: str | Path, out: str | Path, *, rh_key: str,
        app_key: str = DEFAULT_TTS_APP, rh_base: str = RH_BASE) -> Path:
    """最小可用：一段参考音频 + 文案 -> 克隆音色配音。"""
    return RunningHub(rh_key, rh_base).tts(text, ref_audio, out, app_key)


# ---------------------------------------------------------------- CLI

def _main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = argv[1]
    args = {}
    i = 2
    while i < len(argv):
        if argv[i].startswith("--"):
            k = argv[i][2:]
            v = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("--") else "1"
            args[k] = v
            i += 2
        else:
            i += 1
    rh_key = args.get("rh-key") or os.environ.get(RH_KEY_ENV, "")
    ai_key = args.get("ai-key") or os.environ.get(AI_KEY_ENV, "")
    rh_base = args.get("rh-base", RH_BASE)
    ai_base = args.get("ai-base", AI_BASE)
    prog = lambda w, s: print("  等待 %ss · %s" % (w, s), flush=True)

    if cmd == "apps":
        for k, v in APPS.items():
            print("%-30s %-8s %s  %s" % (k, v.get("type"), v.get("app_id") or v.get("workflow_id"), v["name"]))
        return 0
    if cmd == "balance":
        if rh_key:
            try:
                print("RunningHub:", RunningHub(rh_key, rh_base).account())
            except APIError as e:
                print("RunningHub 不可用：", e)
        if ai_key:
            try:
                print("AI 站:", AIHub(ai_key, ai_base).balance())
            except APIError as e:
                print("AI 站 不可用：", e)
        return 0
    if cmd == "tts":
        p = say(args["text"], args["ref"], args["out"], rh_key=rh_key, rh_base=rh_base)
        print("TTS 完成 ->", p)
        return 0
    if cmd == "avatar":
        p = make(args["image"], args["audio"], args["out"], rh_key=rh_key,
                 app_key=args.get("app", DEFAULT_AVATAR_APP), rh_base=rh_base)
        print("数字人完成 ->", p)
        return 0
    if cmd == "stt":
        words = AIHub(ai_key, ai_base).transcribe_words(args["audio"])
        print(json.dumps(words, ensure_ascii=False, indent=1))
        return 0
    if cmd == "image":
        data = AIHub(ai_key, ai_base).image_edit(args["image"], args["prompt"])
        out = Path(args.get("out", "image_edit.png"))
        out.write_bytes(data)
        print("生图完成 ->", out, len(data), "bytes")
        return 0
    print("未知命令：" + cmd)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(_main(sys.argv))
    except APIError as e:
        print("[错误]", e)
        sys.exit(1)
