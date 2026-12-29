# 爆款口播工作台（源码）

一张形象图 + 一条文案 → 配音 → 数字人口播 → 自动匹配素材库画中画素材 → 合成成片。

## 环境
- Windows，Python 3.12
- ffmpeg：设环境变量 `FFMPEG_DIR` 指向含 ffmpeg.exe 的目录；或确保 ffmpeg 在 PATH
- 依赖：`pip install zhconv`（转写繁→简；不装也能跑，只是可能出繁体）

## 首次运行
```
pip install zhconv
python workbench/server.py
```
浏览器打开 http://127.0.0.1:17950/

首次启动自动生成 `workbench/data/`（空库 + 空设置）。到右侧「配音 / 数字人」面板填：
- **AI 站 Key**：转写 / 二创 / 配音 / 试听 / 克隆音色
- **RunningHub Key**：数字人对口型
- 点「上传形象」选一张正脸半身照
- 选音色（内置 6 个；点「克隆音色」可上传参考音频克隆）

## 目录
- `dh_client.py` / `tts_providers.py`：云端接口 SDK（AI 站中转、RunningHub）
- `workbench/server.py`：本地 HTTP 服务 + API + 任务队列
- `workbench/wb.py`：命令行主流程（ingest / rewrite / plan / render / matrix / library）
- `workbench/douyin.py`：抖音短链解析 + 无水印下载（不依赖 yt-dlp）
- `workbench/pipdet.py`：画中画（插入截图/录屏）检测与裁切
- `workbench/media.py`：ffmpeg 封装（抽音、切镜、抽帧、切片、dHash）
- `workbench/studio.py`：文案↔素材匹配、ASS 字幕、比例/画质合成
- `workbench/store.py`：SQLite（scripts / assets / edl）
- `workbench/wbcfg.py`：本地设置（data/settings.json）
- `workbench/ui/`：单页前端（index.html / app.css / app.js）

## 数据目录（workbench/data/，不进压缩包）
`wb.db` 库、`src/` 原片、`audio/` 音轨与试听、`img/`、`clip/` 素材、`avatars/` 形象图、`out/` 成片、`settings.json`（你填的 key，只在本地）

## 命令行（可选）
```
python workbench/wb.py ingest <抖音分享链接>
python workbench/wb.py rewrite <文案id> --n 3
python workbench/wb.py plan <文案id>
python workbench/wb.py render <文案id> --main 主轨.mp4 --ratio 9:16 --quality 1080p --out 成片.mp4
python workbench/wb.py matrix <文案id> --main 主轨.mp4
```
命令行转写/二创需要环境变量 `AI_KEY`（或已保存 settings.json 里的 ai_key）。

## API 摘要
- `POST /api/ingest {url}` 解析入库（下载 + 转写 + 画中画抠素材）
- `POST /api/rewrite {id,n}` 二创
- `GET /api/plan?id=&max=` 预演匹配
- `POST /api/render {id,ratio,quality}` 用现成主轨合成
- `POST /api/produce {id,ratio,quality}` 一键成片：配音→数字人→匹配→合成
- `POST /api/matrix {id}` 六联导出（3 比例 × 2 画质）
- `POST /api/tts_preview {text,voice,speed}` 试听音色
- `POST /api/voice_clone {name,filename,data,consent}` 克隆音色（consent 需用户本人确认）
- `GET/POST /api/settings`；`POST /api/settings/test` 测连接
- `DELETE /api/script/<id>[?with_assets=1]`、`DELETE /api/asset/<id>` 删除
- `GET /api/stats` `/api/scripts` `/api/assets` `/api/script/<id>` `/api/jobs/<id>` `/api/latest`
