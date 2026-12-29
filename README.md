# y2b

YouTube/B站视频下载、字幕处理与 B 站上传工具。

## 快速开始

```bash
uv sync                          # 安装依赖
cp .env.example .env             # 填写配置
python run.py web --port 5003    # 启动 Web 服务
python run.py download <url> [url...]   # 下载一个或多个视频/图片
python run.py upload <video_id>  # 上传 B 站
```

CLI 命令：`web` `download` `upload` `refs` `subtitle` `seasons`，详见 `python run.py --help` 或各 `cli/*.py -h`。

## 配置

复制 `.env.example` 为 `.env`（代理、cookie 同步、上传合集、Web 登录、LLM 翻译），复制 `config/*.example` 为对应文件（B 站/YouTube cookie、术语表）。详见 `config/README.md`。

cookie 过期时运行 `python sync_bili_cookies.py --login` 或 `python sync_youtube_cookies.py --login` 重新同步。

## LLM 翻译（可选）

`.env` 中配置 `LLM_*` 后，字幕处理支持术语提取、上下文翻译、校对、标题翻译，翻译模式 sentence/paragraph 可选。

## 常见问题

- **B 站上传 403**：`python cli/check_bili.py` 验证 cookie，失效则重新 `--login` 同步。
- **YouTube bot 检查**：程序自动刷新 cookies，失败则 `sync_youtube_cookies.py --login`。
- **断点续跑**：重跑 `download` 自动跳过已完成，记录在 `.download_done.json`。
