# y2b

YouTube/B站视频下载、字幕处理与 B 站上传工具。

## 快速开始

### 统一入口

```bash
python run.py <command> [args]
```

### 常用命令

| 命令 | 说明 | 示例 |
|------|------|------|
| `web` | 启动 Web 服务 | `python run.py web --port 5003` |
| `download` | 批量下载视频/图片 | `python run.py download <url> [url...]` |
| `upload` | 上传视频到 B 站 | `python run.py upload <video_id>` |
| `refs` | 抓取视频参考信息 | `python run.py refs <url>` |
| `subtitle` | 字幕处理 | `python run.py subtitle ...` |
| `seasons` | B 站合集管理 | `python run.py seasons ...` |

### 下载示例

```bash
# 单个视频
python run.py download https://www.youtube.com/watch?v=xxx

# 批量下载（文件列表）
python run.py download -f urls.txt

# 并发下载
python run.py download --workers 3 url1 url2 url3

# 断点续跑（自动跳过已完成）
python run.py download -f urls.txt

# 重试失败的 URL
python run.py download --retry-failed -f urls.txt
```

## 目录结构

```
y2b/
├── run.py              # 统一入口
├── cli/                # 命令行工具
│   ├── download.py     # 批量下载编排
│   ├── download_one.py # 单条下载（子进程调用）
│   ├── upload.py       # B 站上传
│   ├── refs.py         # 参考信息抓取
│   ├── subtitle.py     # 字幕处理
│   ├── seasons.py      # 合集管理
│   └── core/           # CLI 专用工具
│       ├── url_kind.py # URL 平台识别
│       ├── state.py    # 批量状态文件
│       ├── video.py    # yt-dlp 视频下载
│       └── image.py    # 图片下载
├── src/                # Web 应用 + 核心逻辑
│   ├── app.py          # Flask 应用工厂
│   ├── controllers/    # 路由处理
│   └── utils/          # 业务工具
├── config/             # 配置文件
├── static/             # 静态资源
└── tests/              # 测试
```

## 配置

- `config/_bili_cookie.json` — B 站登录 cookie（SESSDATA, bili_jct, buvid3）
- `config/youtube_cookies.txt` — YouTube cookies（Netscape 格式）
- `config/_upload.json` — 上传配置（合集等）

## 依赖

- Python 3.10+
- yt-dlp（自动更新）
- bilibili-api-python
- Flask
- httpx

## 常见问题

### B 站上传 403

程序启动时会自动预检 B 站 cookie，上传前也会快速验证。若失效，更新 `config/_bili_cookie.json`。

### YouTube bot 检查

程序会自动尝试刷新 `config/youtube_cookies.txt`。若仍失败，手动导出新 cookie 覆盖该文件。

### 下载断点续传

- 视频：`.part` 文件自动续传
- 批量任务：`.download_done.json` 记录状态，重跑自动跳过
