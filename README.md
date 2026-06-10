# Pixiv MCP Server

A Model Context Protocol (MCP) server for Pixiv, enabling LLMs to search, browse, and download illustrations directly.

## ✨ Key Features

- **Search & Discovery**: Search illustrations and users by keywords (tags/title), view rankings, and trending tags.
- **Details & Previews**: Get detailed illustration info with a local proxy to bypass Referer restrictions, allowing LLMs to see images.
- **Download Management**: Asynchronous background downloads (auto-converts Ugoira to GIF/WebP) with task status tracking.
- **Personalization**: Access user bookmarks, following lists, and official recommendations (Authentication required).
- **Structured Output**: All tools return Pydantic models for type-safe and easy-to-parse data.

## 🚀 Quick Start

### 1. Installation

Requires Python 3.10+. Install dependencies using `uv` (recommended) or `pip`:

```bash
uv sync
```

### 2. Configuration

Copy `.env.example` to `.env` (create if missing) and set environment variables:

```ini
# (Optional) Pixiv Refresh Token for personalized content & R-18 downloads
# See get_token.py for instructions
PIXIV_REFRESH_TOKEN=your_refresh_token_here

# (Optional) Download path, defaults to ./downloads
DOWNLOAD_PATH=./downloads

# (Optional) Proxy settings (Required in some regions)
HTTPS_PROXY=http://127.0.0.1:7890
```

### 3. Running

```bash
# stdio mode (default, for Claude Desktop and local clients)
uv run pixiv-mcp-server

# SSE mode (Server-Sent Events)
uv run pixiv-mcp-server sse --host 0.0.0.0 --port 8000

# HTTP mode (Streamable HTTP, recommended for web deployment)
uv run pixiv-mcp-server http --host 0.0.0.0 --port 8000

# Debug with MCP Inspector
npx -y @modelcontextprotocol/inspector uv run pixiv-mcp-server
```

### 4. MCP Client Configuration

Add the following to your MCP client (e.g., Claude Desktop):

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

> Replace `/path/to/pixiv-mcp-server` with your actual project path

## 🛠️ MCP Tools

### Search
- `search_illust`: Search illustrations (supports R-18 filter)
- `search_user`: Search users
- `get_trending_tags`: Get current trending tags

### Illust
- `get_illust_detail`: Get illustration details
- `get_illust_ranking`: Get rankings (daily/weekly/monthly)
- `get_illust_related`: Get related/similar works
- `get_illust_recommended`: Get official recommendations (Auth required)

### User
- `get_user_bookmarks`: Get user bookmarks (Auth required)
- `get_user_following`: Get user following list (Auth required)

### Download
- `download`: Create background download tasks (batch support)
- `manage_download_tasks`: Query or cancel download tasks

### Utils
- `next_page`: Fetch next page based on previous command context
- `update_setting`: Update server configuration at runtime

## 📦 Resources

- `pixiv://config`: View current server configuration
- `pixiv://tasks`: View current download task queue

## 📝 Prompts

- `search_prompt`: Generate standard search instructions
- `download_prompt`: Generate standard download flow instructions

## ⚠️ Disclaimer

This project is for educational and research purposes only. All Pixiv image copyrights belong to their respective authors. Do not use this project for illegal scraping or commercial purposes. Use at your own risk.
