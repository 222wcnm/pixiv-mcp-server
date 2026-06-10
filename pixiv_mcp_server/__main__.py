"""
Pixiv MCP Server 入口点

使用 FastMCP 构建 MCP 服务器，符合 MCP 规范最佳实践。
"""

import logging
import os
from dataclasses import dataclass
from typing import Optional

import urllib3
from dotenv import load_dotenv

from .api_client import initialize_api_client
from .config import settings
from .downloader import HAS_FFMPEG
from .preview_proxy import start_preview_proxy
from .state import state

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


def _setup_environment():
    """
    加载并解析所有环境变量。

    处理部分 MCP 客户端将值以 `KEY=VALUE` 形式传入的兼容性问题。
    """
    load_dotenv()

    # 白名单动态生成自 config.py，并额外包含通用代理变量
    whitelist_keys = {key.upper() for key in settings.model_fields}
    whitelist_keys.update(["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"])

    # 快照环境，避免遍历过程中修改带来的副作用
    env_snapshot = dict(os.environ)

    # 修复 KEY=VALUE 格式的环境变量
    _fix_key_value_format(whitelist_keys, env_snapshot)

    # 解析多行 KEY=VALUE 文本
    _parse_multiline_env(whitelist_keys, env_snapshot)


def _fix_key_value_format(whitelist_keys: set, env_snapshot: dict):
    """修复 KEY=VALUE 格式的环境变量"""
    for key in list(whitelist_keys):
        candidates = []
        if key in env_snapshot:
            candidates.append((key, env_snapshot[key]))
        lower_key = key.lower()
        if lower_key in env_snapshot and lower_key != key:
            candidates.append((key, env_snapshot[lower_key]))

        for target_key, raw_value in candidates:
            if not isinstance(raw_value, str) or "=" not in raw_value:
                continue
            try:
                k, v = raw_value.split("=", 1)
                if k.strip().lower() == target_key.lower():
                    os.environ[target_key] = v
            except Exception:
                pass


def _parse_multiline_env(whitelist_keys: set, env_snapshot: dict):
    """解析多行 KEY=VALUE 文本"""
    for _any_key, any_value in env_snapshot.items():
        if not isinstance(any_value, str) or "=" not in any_value:
            continue
        if "\n" not in any_value:
            continue
        for line in any_value.splitlines():
            line = line.strip()
            if not line or "=" not in line:
                continue
            try:
                raw_k, raw_v = line.split("=", 1)
                matched = next(
                    (wk for wk in whitelist_keys if wk.lower() == raw_k.strip().lower()), None
                )
                if matched:
                    os.environ[matched] = raw_v
            except Exception:
                pass


def _try_authenticate() -> tuple[bool, Optional[int]]:
    """
    尝试自动认证。

    Returns:
        (is_authenticated, user_id) 元组
    """
    if not state.refresh_token:
        logger.info("未在环境中找到 refresh_token，将以匿名模式运行。")
        return False, None

    logger.info("检测到 refresh_token，正在尝试自动认证...")
    try:
        state.api.auth(refresh_token=state.refresh_token)
        user_id = state.api.user_id
        logger.info(f"自动认证成功！用户ID: {user_id}")
        return True, user_id
    except Exception as e:
        logger.warning(f"自动认证失败: {e}")
        logger.warning("将以匿名模式运行。请检查 REFRESH_TOKEN 是否有效或网络/代理设置。")
        return False, None


def _initialize_server():
    """
    服务器启动时的初始化逻辑。

    在 main() 启动 MCP server 之前执行。
    """
    logger.info("Pixiv MCP 服务器启动中...")

    # 1. 设置环境变量
    _setup_environment()

    # 2. 初始化 API 客户端
    initialize_api_client()

    # 3. 启动预览代理（后台线程）
    if state.preview_proxy_enabled:
        try:
            start_preview_proxy(
                host=state.preview_proxy_host,
                port=state.preview_proxy_port,
                proxy=settings.https_proxy,
            )
        except Exception as e:
            logger.warning(f"预览代理启动失败: {e}")

    # 4. 创建下载目录
    os.makedirs(state.download_path, exist_ok=True)
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    # 5. 打印配置信息
    logger.info(f"默认下载路径: {state.download_path}")
    logger.info(f"文件名模板: {state.filename_template}")
    logger.info(f"FFmpeg支持: {'是' if HAS_FFMPEG else '否'}")
    logger.info(
        f"预览代理: {'启用' if state.preview_proxy_enabled else '禁用'}"
        + (
            ""
            if not state.preview_proxy_enabled
            else f" (http://{state.preview_proxy_host}:{state.preview_proxy_port}/pximg?url=...)"
        )
    )

    # 6. 尝试认证
    is_authenticated, user_id = _try_authenticate()
    state.is_authenticated = is_authenticated
    state.user_id = user_id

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

    # 初始化服务器
    _initialize_server()

    # 延迟导入 mcp，避免循环依赖
    from .tools import mcp

    _warn_if_remote_transport_exposed(args.transport, args.host)

    # 根据传输模式启动服务器
    if args.transport == "sse":
        logger.info(f"启动 SSE 模式: http://{args.host}:{args.port}")
        mcp.run(transport="sse", host=args.host, port=args.port)
    elif args.transport == "http":
        logger.info(f"启动 HTTP 模式: http://{args.host}:{args.port}")
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")

    logger.info("Pixiv MCP 服务器已停止。")


if __name__ == "__main__":
    main()
