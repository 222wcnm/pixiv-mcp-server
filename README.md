# Pixiv MCP Server

A Model Context Protocol (MCP) server for Pixiv, enabling LLMs to search, browse, and download illustrations directly.

## ✨ Key Features

- **Search & Discovery**: Search illustrations and users by keywords (tags/title), view rankings, and trending tags.
- **Details & Previews**: Get detailed illustration info with a local proxy to bypass Referer restrictions, allowing LLMs to see images.
- **Download Management**: Asynchronous background downloads (auto-converts Ugoira to GIF/WebP) with task status tracking.
- **Personalization**: Access user bookmarks, following lists, and official recommendations (Authentication required).
- **Structured Output**: All tools return structured JSON and publish an MCP output schema for clients.

## 🚀 Quick Start

### 1. Installation

Requires Python 3.10+. Install dependencies using `uv` (recommended) or `pip`:

```bash
uv sync
```

### 2. Configuration

Copy `.env.example` to `.env` (create if missing) and set environment variables:

```ini
# Pixiv Refresh Token (required for Pixiv API tools)
# Recommended: run `uvx gppt login -j` and copy the JSON `refresh_token`
PIXIV_REFRESH_TOKEN=your_refresh_token_here

# (Optional) Download path, defaults to ./downloads
DOWNLOAD_PATH=./downloads

# (Optional) Proxy settings (Required in some regions)
HTTPS_PROXY=http://127.0.0.1:7890
```

`HTTPS_PROXY` is passed to PixivPy3 as both `http` and `https` requests proxies. The preview image proxy uses the same proxy URL when it fetches upstream Pixiv images.

Recommended ways to obtain a Pixiv Refresh Token:

```bash
# Preferred: browser OAuth flow maintained by gppt
uvx gppt login -j

# If your network needs a proxy
HTTPS_PROXY=http://127.0.0.1:7890 uvx gppt login -j

# Fallback: built-in manual callback helper
uv run python get_token.py --env-file .env
```

The built-in helper writes `.env` next to `get_token.py` by default. If writing `.env` fails, it will show the target path and ask before printing the full `PIXIV_REFRESH_TOKEN=...` line for manual saving.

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

HTTP and SSE transports do not add authentication by themselves. If you bind to a non-local host such as `0.0.0.0`, place the server behind an authenticated reverse proxy or restrict network access.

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
- `next_page`: Fetch next page from an explicit `cursor`
- `update_setting`: Update server configuration at runtime

## v3 Response Format

All MCP tools return the same envelope:

```json
{
  "ok": true,
  "data": {},
  "error": null,
  "meta": {},
  "display_markdown": "optional markdown for clients"
}
```

Structured fields such as `cards`, `illust`, `tags`, `task_ids`, `tasks`, and `results` live under `data`. Counts, messages, pagination, and restart hints live under `meta`. Markdown is display-only and should not be treated as the data model.

Pagination is stateless. Search/list tools return `meta.pagination.cursor` when another page exists:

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

Pass that value to `next_page(cursor)` to continue.

## v2 to v3 Migration

| v2 | v3 |
| --- | --- |
| `next_page()` used server-side previous-command state | `next_page(cursor)` uses `meta.pagination.cursor` |
| `cards`, `illust`, `tags`, `task_ids`, `tasks` at top level | Moved under `data` |
| `markdown` / `summary` as primary output | `display_markdown` is optional display text |
| `filtered_count`, `display_count`, pagination at top level | Moved under `meta` |
| `update_setting` accepted broad keys | Only runtime-safe keys are accepted; proxy, host, port, and refresh token require restart |

## 📦 Resources

- `pixiv://config`: View current server configuration
- `pixiv://tasks`: View current download task queue

## 📝 Prompts

- `search_prompt`: Generate standard search instructions
- `download_prompt`: Generate standard download flow instructions

## 📦 Release (Maintainers)

> **Versioning**: Update `[project].version` in `pyproject.toml` before uploading. PyPI does not allow reusing distribution filenames for the same project name, version, and distribution type.
> **Credentials**: The release script uses `UV_PUBLISH_TOKEN` when set; otherwise it reads the matching `[pypi]` or `[testpypi]` token from `$HOME\.pypirc`.

```powershell
# Build + test + sdist safety check + package metadata validation (no upload)
.\scripts\pypi_release.ps1

# Upload to TestPyPI
.\scripts\pypi_release.ps1 -TestPyPI -Upload

# Upload to PyPI
.\scripts\pypi_release.ps1 -Upload
```

## ⚠️ Disclaimer

This project is for educational and research purposes only. All Pixiv image copyrights belong to their respective authors. Do not use this project for illegal scraping or commercial purposes. Use at your own risk.
