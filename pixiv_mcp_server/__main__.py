"""
Pixiv MCP Server 入口点

使用 FastMCP 构建 MCP 服务器，符合 MCP 规范最佳实践。
"""

import logging
import os
from dataclasses import dataclass
from typing import Optional

import urllib3

from .api_client import initialize_api_client
from .auth import AuthService
from .config import Settings, settings
from .downloader import HAS_FFMPEG
from .preview_proxy import start_preview_proxy
from .state import PixivState, state
from .tools import create_server

# 配置日志（在模块加载时执行）
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("pixiv-mcp-server")


@dataclass
class AppContext:
    """
    应用上下文，用于存储认证状态等信息。
    """

    is_authenticated: bool
    user_id: Optional[int]


def _try_authenticate(app_state: PixivState) -> tuple[bool, Optional[int]]:
    """
    尝试自动认证。

    Returns:
        (is_authenticated, user_id) 元组
    """
    result = AuthService(app_state.api, app_state.refresh_token).authenticate()
    return result.is_authenticated, result.user_id


def _warn_missing_refresh_token(app_state: PixivState) -> None:
    if app_state.refresh_token:
        return
    logger.warning("未检测到 PIXIV_REFRESH_TOKEN；需要认证的 Pixiv 工具将不可用。")
    logger.warning("推荐运行 `uvx gppt login -j` 获取 refresh_token，然后写入项目 .env。")
    logger.warning("也可以运行 `uv run python get_token.py --env-file .env` 使用内置向导。")


def _initialize_server(app_settings: Settings, app_state: PixivState) -> AppContext:
    """
    服务器启动时的初始化逻辑。

    在 main() 启动 MCP server 之前执行。
    """
    logger.info("Pixiv MCP 服务器启动中...")

    # 1. 初始化 API 客户端
    initialize_api_client(app_state)

    # 2. 启动预览代理（后台线程）
    if app_state.preview_proxy_enabled:
        try:
            start_preview_proxy(
                host=app_state.preview_proxy_host,
                port=app_state.preview_proxy_port,
                proxy=app_settings.https_proxy,
            )
        except Exception as e:
            logger.warning(f"预览代理启动失败: {e}")

    # 3. 创建下载目录
    os.makedirs(app_state.download_path, exist_ok=True)
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    # 4. 打印配置信息
    logger.info(f"默认下载路径: {app_state.download_path}")
    logger.info(f"文件名模板: {app_state.filename_template}")
    logger.info(f"FFmpeg支持: {'是' if HAS_FFMPEG else '否'}")
    logger.info(
        f"预览代理: {'启用' if app_state.preview_proxy_enabled else '禁用'}"
        + (
            ""
            if not app_state.preview_proxy_enabled
            else f" (http://{app_state.preview_proxy_host}:{app_state.preview_proxy_port}/pximg?url=...)"
        )
    )

    # 5. 尝试认证
    _warn_missing_refresh_token(app_state)
    is_authenticated, user_id = _try_authenticate(app_state)
    app_state.is_authenticated = is_authenticated
    app_state.user_id = user_id

    return AppContext(is_authenticated=is_authenticated, user_id=user_id)


def _warn_if_remote_transport_exposed(transport: str, host: str) -> None:
    """Warn when HTTP/SSE transport is bound to a non-local interface without built-in auth."""
    if transport not in {"http", "sse"}:
        return
    if host in {"127.0.0.1", "localhost", "::1"}:
        return
    logger.warning(
        "HTTP/SSE 模式当前没有内置鉴权；监听非本地地址时请务必放在带认证的反向代理之后。"
    )


def main():
    """主函数：初始化并执行服务器"""
    import argparse

    parser = argparse.ArgumentParser(description="Pixiv MCP Server")
    parser.add_argument(
        "transport",
        nargs="?",
        default="stdio",
        choices=["stdio", "sse", "http"],
        help="传输模式: stdio (默认), sse, http",
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="HTTP/SSE 服务器监听地址 (默认: 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="HTTP/SSE 服务器监听端口 (默认: 8000)"
    )
    args = parser.parse_args()

    # 初始化服务器并基于同一份 Settings/PixivState 创建 MCP 实例
    _initialize_server(settings, state)
    mcp = create_server(settings, state)

    _warn_if_remote_transport_exposed(args.transport, args.host)
    mcp.settings.host = args.host
    mcp.settings.port = args.port

    # 根据传输模式启动服务器
    if args.transport == "sse":
        logger.info(f"启动 SSE 模式: http://{args.host}:{args.port}")
        mcp.run(transport="sse")
    elif args.transport == "http":
        logger.info(f"启动 HTTP 模式: http://{args.host}:{args.port}")
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")

    logger.info("Pixiv MCP 服务器已停止。")


if __name__ == "__main__":
    main()
