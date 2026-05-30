---
name: twikit
description: |
  当用户提到推特、Twitter、X、推文、twikit、Twitter API、
  或 twikit/、mcp/twikit-skills/ 下的文件时使用。
  这是一个自托管的 Twitter/X API 网关项目。
---

# Twikit — Twitter/X API 网关

## 项目概述

基于 [twikit](https://github.com/d60/twikit) v2.3.3 逆向工程库的自托管 HTTP API 网关。提供搜索推文/用户、获取用户信息/趋势、下载媒体等 REST 接口。附带 MCP 服务器，支持 AI 工具链集成。

## 关键文件

| 文件 | 说明 |
|---|---|
| `twikit_http_server.py` | 主 HTTP API 服务器（基于 Python `http.server`） |
| `twikit/` | Twikit 库源码（定制版 v2.3.3） |
| `cookies.json` | Twitter 会话 cookies（已 gitignore） |
| `downloads/` | 媒体下载输出目录 |

### 调试脚本（项目根目录）

| 脚本 | 用途 |
|---|---|
| `debug_twikit*.py` | 测试 twikit 库集成 |
| `debug_proxy*.py` | 测试反向代理到 x.com |
| `debug_search.py` | 测试搜索 API |
| `debug_user*.py` | 测试用户信息/推文 API |
| `debug_httpx.py` | 测试 httpx HTTP 客户端 |
| `debug_x_login.py` | 测试 X 登录流程 |
| `extract_query_ids.py` | 提取 Twitter GraphQL query IDs |
| `test_api.py` | 测试 HTTP 服务器端点 |

## HTTP 服务器 (`twikit_http_server.py`)

### 架构

- `TwikitService` — 封装 `twikit.Client`，提供异步方法
- `AsyncExecutor` — 单守护线程运行持久 asyncio 事件循环，避免 `Event loop is closed` 问题
- `RequestHandler` — `BaseHTTPRequestHandler` 子类，负责 GET/POST 路由
- `ThreadingTCPServer` — 每个请求一个线程
- 反向代理 `/x/*` → `https://x.com/`，支持浏览器端 OAuth 流程

### API 端点

全部返回 JSON，启用 CORS。

| 方法 | 路径 | 参数 | 说明 |
|---|---|---|---|
| GET | `/` | — | API 文档 / 健康检查 |
| GET | `/api/search` | `q`, `type` (Latest/Top), `count` | 搜索推文 |
| GET | `/api/search/user` | `q`, `count` | 搜索用户 |
| GET | `/api/user/info` | `username` | 获取用户信息 |
| GET | `/api/user/tweets` | `username`, `count` | 获取用户推文 |
| GET | `/api/trends` | — | 获取热门趋势 |
| GET | `/api/download/tweet` | `tweet_id`, `output_dir` | 下载推文媒体（图片/视频/GIF） |
| GET | `/api/download/user` | `username`, `count`, `output_dir` | 批量下载用户媒体 |
| POST | `/api/search` | `query`, `search_type`, `count` | 搜索推文（POST 版本） |
| POST | `/api/search/user` | `query`, `count` | 搜索用户（POST 版本） |
| POST | `/api/user/info` | `username` | 用户信息（POST 版本） |
| POST | `/api/user/tweets` | `username`, `count` | 用户推文（POST 版本） |
| POST | `/api/download/tweet` | `tweet_id`, `output_dir` | 下载推文媒体（POST 版本） |
| POST | `/api/download/user` | `username`, `count`, `output_dir` | 下载用户媒体（POST 版本） |

### 启动

```bash
# 默认 0.0.0.0:8000
python twikit_http_server.py

# 自定义主机/端口
python twikit_http_server.py --host 127.0.0.1 --port 8002
```

### 认证方式

通过 Twitter cookies（auth_token、ct0 等）认证。Cookies 持久化存储在项目根目录的 `cookies.json` 中。认证方式：在浏览器中使用 `/x/login` 反向代理完成登录，或手动将有效 cookies 放入 `cookies.json`。

## MCP 服务器 (`mcp/twikit-skills/`)

Node.js MCP 服务器，将 twikit 能力暴露为 AI 工具。

### 工具列表

| 工具 | 调用接口 | 说明 |
|---|---|---|
| `twikit_ping` | `GET /` | 健康检查 |
| `twikit_search` | `GET /api/search` | 搜索推文 |
| `twikit_user_info` | `GET /api/user/info` | 获取用户信息 |
| `twikit_user_tweets` | `GET /api/user/tweets` | 获取用户推文 |
| `twikit_trends` | `GET /api/trends` | 获取热门趋势 |
| `twikit_download_tweet` | `GET /api/download/tweet` | 下载推文媒体 |
| `twikit_download_user` | `GET /api/download/user` | 下载用户媒体 |
| `telegram_send_video` | — | 通过 Bot API 发送视频到 Telegram |
| `telegram_send_photo` | — | 通过 Bot API 发送图片到 Telegram |

### 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `TWIKIT_BASE_URL` | `http://127.0.0.1:8002` | Twikit HTTP 服务器地址 |
| `TWIKIT_REPO_ROOT` | *(自动)* | 项目根目录（从 `index.js` 上两级） |
| `TELEGRAM_BOT_TOKEN` | — | Telegram Bot API 令牌 |
| `TELEGRAM_CHAT_ID` | — | 默认 Telegram 聊天 ID |

### 启动

```bash
cd mcp/twikit-skills
node index.js
```

## Twikit 库 (`twikit/`)

### 核心模块

| 模块 | 说明 |
|---|---|
| `client/client.py` | 主 `Client` 类 — 登录、搜索、用户、推文操作 |
| `client/gql.py` | GraphQL API 客户端 |
| `client/v11.py` | REST v1.1 API 客户端 |
| `tweet.py` | `Tweet` 模型，支持媒体下载 |
| `user.py` | `User` 模型 |
| `errors.py` | 异常类 |
| `streaming.py` | 实时流支持 |
| `_captcha/` | 验证码解决（Capsolver 集成） |
| `x_client_transaction/` | X 客户端事务迁移处理 |

### 常用代码模式

```python
from twikit import Client

client = Client('en-US')
client.load_cookies('cookies.json')

# 搜索推文
tweets = await client.search_tweet('查询关键词', product='Latest')

# 获取用户
user = await client.get_user_by_screen_name('用户名')

# 获取用户推文
tweets = await user.get_tweets('Tweets')

# 下载媒体
for media in tweet.media:
    if media.type == 'photo':
        await media.download('output.jpg')
    elif media.type == 'video':
        best = max(media.streams, key=lambda s: s.bitrate or 0)
        await best.download('output.mp4')
```

## 依赖

```
Python:  httpx, beautifulsoup4, pyotp, filetype, m3u8
Node:    @modelcontextprotocol/sdk, axios, form-data
```

## 常用操作

- **启动服务器**: `python twikit_http_server.py`
- **运行 MCP 服务器**: `cd mcp/twikit-skills && node index.js`
- **测试 API**: `python test_api.py`
- **调试 twikit**: 运行任意 `debug_*.py` 脚本
