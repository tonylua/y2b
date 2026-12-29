# 配置文件说明

## 环境变量（.env）

复制 `.env.example` 为 `.env`，填写实际值：

- **YouTube/B站代理**：`Y2B_YOUTUBE_PROXY`、`Y2B_BILI_PROXY`
- **Cookie 同步**：`Y2B_COOKIE_SYNC_INTERVAL`、`Y2B_BILI_COOKIE_SYNC_INTERVAL`、`Y2B_COOKIE_AUTO_SYNC`、`Y2B_BILI_COOKIE_AUTO_SYNC`
- **LLM 配置**：`LLM_ENABLED`、`LLM_PROVIDER`、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_FEATURE_*`、`LLM_TRANSLATION_*`
- **上传配置**：`UPLOAD_SEASON_ID`、`UPLOAD_SEASON_TITLE`
- **应用账户**：`APP_USERNAME`、`APP_PASSWORD`

## 配置文件（config/）

| 文件 | 用途 | 说明 |
|------|------|------|
| `bili_cookie.json` | B站 cookie | 运行 `python sync_bili_cookies.py --login` 自动生成 |
| `youtube_cookies.txt` | YouTube cookie | 运行 `python sync_youtube_cookies.py --login` 自动生成 |
| `glossary.json` | 术语表 | 翻译时强制替换的术语，可手动添加 |

## 示例文件（*.example）

所有敏感配置都有 `.example` 模板，复制并修改即可使用：

- `.env.example` → `.env`
- `config/bili_cookie.json.example` → `config/bili_cookie.json`
- `config/youtube_cookies.txt.example` → `config/youtube_cookies.txt`
