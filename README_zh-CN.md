# Pixiv MCP Server

一个基于 Model Context Protocol (MCP) 的 Pixiv 接口服务，允许 LLM 直接搜索、浏览和下载 Pixiv 插画。

## ✨ 核心特性

- **搜索与发现**: 支持按关键词（标签/标题）搜索插画和用户，查看排行榜和热门标签。
- **详情与预览**: 获取插画详细信息，支持本地反代服务解决 Referer 限制，让 LLM 能直接看到图片。
- **下载管理**: 支持后台异步下载插画（自动处理动图 Ugoira 转 GIF/WebP），并提供任务状态查询。
- **个性化**: 支持查看用户收藏、关注列表和官方推荐（需认证）。
- **规范输出**: 所有工具均返回结构化的 Pydantic 模型数据，方便 LLM 解析。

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
# (可选) Pixiv 认证 Token，用于访问个性化内容和下载 R-18 作品
# 获取方法见 get_token.py
PIXIV_REFRESH_TOKEN=your_refresh_token_here

# (可选) 下载保存路径，默认为 ./downloads
DOWNLOAD_PATH=./downloads

# (可选) 代理设置 (如果在中国大陆，必须配置)
HTTPS_PROXY=http://127.0.0.1:7890
```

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
- `next_page`: 翻页工具 (基于上一条指令上下文)
- `update_setting`: 动态更新服务器配置

## 📦 Resources (资源)

- `pixiv://config`: 查看当前服务器配置和状态
- `pixiv://tasks`: 查看当前下载任务队列

## 📝 Prompts (提示词)

- `search_prompt`: 生成标准的搜索指令
- `download_prompt`: 生成标准的下载流程指令

## ⚠️ 免责声明

本项目仅供学习交流使用。所有 Pixiv 图片版权归原作者所有。请勿将本项目用于非法抓取或商业用途。使用本项目产生的任何后果由使用者自行承担。
