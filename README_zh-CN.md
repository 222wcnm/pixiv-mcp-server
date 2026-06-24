# Pixiv MCP Server

一个基于 Model Context Protocol (MCP) 的 Pixiv 接口服务，允许 LLM 直接搜索、浏览和下载 Pixiv 插画。

## ✨ 核心特性

- **搜索与发现**: 支持按关键词（标签/标题）搜索插画和用户，查看排行榜和热门标签。
- **详情与预览**: 获取插画详细信息，支持本地反代服务解决 Referer 限制，让 LLM 能直接看到图片。
- **下载管理**: 支持后台异步下载插画（自动处理动图 Ugoira 转 GIF/WebP），并提供任务状态查询。
- **个性化**: 支持查看用户收藏、关注列表和官方推荐（需认证）。
- **规范输出**: 所有工具均返回结构化 JSON，并向客户端发布 MCP 输出 Schema。

## 🚀 快速开始

### 1. 安装

确保 Python 3.10+ 环境，使用 uv 或 pip 安装依赖：

```bash
# 推荐使用 uv
uv sync
```

### 2. 配置

复制 `.env.example` 为 `.env`（如果不存在则手动创建），并设置环境变量：

```ini
# Pixiv Refresh Token（Pixiv API 工具必需）
# 推荐运行 `uvx gppt login -j`，复制 JSON 中的 `refresh_token`
PIXIV_REFRESH_TOKEN=your_refresh_token_here

# (可选) 下载保存路径，默认为 ./downloads
DOWNLOAD_PATH=./downloads

# (可选) 代理设置 (如果在中国大陆，必须配置)
HTTPS_PROXY=http://127.0.0.1:7890
```

`HTTPS_PROXY` 会作为 PixivPy3 的 `http`/`https` requests 代理传入。预览图片反代拉取 Pixiv 上游图片时也会复用同一个代理地址。

推荐的 Pixiv Refresh Token 获取方式：

```powershell
# 推荐：使用 gppt 的浏览器 OAuth 流程
uvx gppt login -j

# 如果网络需要代理
$env:HTTPS_PROXY="http://127.0.0.1:7890"; uvx gppt login -j

# 备用：使用项目内置的手动 callback 向导
uv run python get_token.py --env-file .env
```

内置向导默认会把 `.env` 写到 `get_token.py` 所在目录。若写入失败，它会显示目标路径，并在你确认后打印完整的 `PIXIV_REFRESH_TOKEN=...` 行，方便手动保存。

### 3. 运行

```bash
# stdio 模式 (默认，用于 Claude Desktop 等本地客户端)
uv run pixiv-mcp-server

# SSE 模式 (Server-Sent Events)
uv run pixiv-mcp-server sse --host 0.0.0.0 --port 8000

# HTTP 模式 (Streamable HTTP，推荐用于 Web 部署)
uv run pixiv-mcp-server http --host 0.0.0.0 --port 8000

# MCP Inspector 调试
npx -y @modelcontextprotocol/inspector uv run pixiv-mcp-server
```

HTTP 与 SSE transport 本身不提供鉴权。如果监听 `0.0.0.0` 等非本地地址，请放在带认证的反向代理之后，或通过防火墙限制访问来源。

### 4. MCP 客户端配置

将以下配置添加到您的 MCP 客户端（如 Claude Desktop）：

```json
{
  "mcpServers": {
    "pixiv": {
      "command": "uv",
      "args": ["--directory", "/path/to/pixiv-mcp-server", "run", "pixiv-mcp-server"],
      "env": {
        "PIXIV_REFRESH_TOKEN": "your_token_here"
      }
    }
  }
}
```

> 将 `/path/to/pixiv-mcp-server` 替换为实际项目路径

## 🛠️ MCP 工具列表

### Search
- `search_illust`: 搜索插画 (支持 R-18 过滤)
- `search_user`: 搜索用户
- `get_trending_tags`: 获取当前热门标签

### Illust
- `get_illust_detail`: 获取插画详情
- `get_illust_ranking`: 获取排行榜 (日榜/周榜/月榜等)
- `get_illust_related`: 获取相关/相似作品推荐
- `get_illust_recommended`: 获取首页推荐 (需认证)

### User
- `get_user_bookmarks`: 获取用户收藏 (需认证)
- `get_user_following`: 获取用户关注列表 (需认证)

### Download
- `download`: 创建后台下载任务 (支持批量)
- `manage_download_tasks`: 查询或取消下载任务

### Utils
- `next_page`: 基于显式 `cursor` 的翻页工具
- `update_setting`: 动态更新服务器配置

## v3 响应格式

所有 MCP 工具都返回统一 envelope：

```json
{
  "ok": true,
  "data": {},
  "error": null,
  "meta": {},
  "display_markdown": "可选的客户端展示 Markdown"
}
```

`cards`、`illust`、`tags`、`task_ids`、`tasks`、`results` 等结构化字段位于 `data`。计数、提示消息、分页、是否需要重启等信息位于 `meta`。Markdown 只用于展示，不再作为主数据模型。

分页不再依赖全局上一条指令状态。搜索和列表类工具在存在下一页时返回 `meta.pagination.cursor`：

```json
{
  "meta": {
    "pagination": {
      "has_more": true,
      "cursor": "..."
    }
  }
}
```

将该值传给 `next_page(cursor)` 即可继续翻页。

## v2 -> v3 迁移表

| v2 | v3 |
| --- | --- |
| `next_page()` 依赖服务端上一条指令状态 | `next_page(cursor)` 使用 `meta.pagination.cursor` |
| 顶层 `cards`、`illust`、`tags`、`task_ids`、`tasks` | 移入 `data` |
| `markdown` / `summary` 作为主要输出 | `display_markdown` 仅作为可选展示文本 |
| 顶层 `filtered_count`、`display_count`、分页信息 | 移入 `meta` |
| `update_setting` 可尝试更新较多配置 | 仅允许运行时安全配置；代理、host、port、refresh token 需要重启 |

## 📦 Resources (资源)

- `pixiv://config`: 查看当前服务器配置和状态
- `pixiv://tasks`: 查看当前下载任务队列

## 📝 Prompts (提示词)

- `search_prompt`: 生成标准的搜索指令
- `download_prompt`: 生成标准的下载流程指令

## 📦 发布 (维护者)

> **版本号**: 上传 PyPI 前先更新 `pyproject.toml` 中的 `[project].version`。PyPI 不允许复用同一项目名、版本号和分发类型组合生成的文件名。
> **凭据**: 发布脚本优先使用 `UV_PUBLISH_TOKEN`；未设置时，会读取 `$HOME\.pypirc` 中对应的 `[pypi]` 或 `[testpypi]` token。

```powershell
# 构建 + 测试 + sdist 安全检查 + 包元数据校验（不上传）
.\scripts\pypi_release.ps1

# 上传到 TestPyPI
.\scripts\pypi_release.ps1 -TestPyPI -Upload

# 上传到 PyPI
.\scripts\pypi_release.ps1 -Upload
```

## ⚠️ 免责声明

本项目仅供学习交流使用。所有 Pixiv 图片版权归原作者所有。请勿将本项目用于非法抓取或商业用途。使用本项目产生的任何后果由使用者自行承担。
