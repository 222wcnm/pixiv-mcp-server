"""
Pixiv MCP Server Tools

FastMCP 工具定义，符合 MCP 最佳实践：
- 使用 Context 注入进行日志和进度报告
- 使用 Pydantic Field 添加参数描述和验证
- 由 ToolRegistry 显式接收 Settings/PixivState，避免工具函数依赖模块级可变全局
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

from .config import Settings
from .config import settings as default_settings
from .download_service import DownloadOptions
from .models import tool_error, tool_ok
from .pagination import InvalidCursor, decode_cursor, encode_cursor, parse_next_url_params
from .state import PixivState
from .state import state as default_state
from .utils import (
    _extract_card_from_illust,
    _extract_card_from_user,
    _is_nsfw,
    build_proxy_base,
    ensure_json_serializable,
    format_illust_summary,
    format_user_summary,
    handle_api_error,
    inject_proxy_into_trend_tags,
    inject_proxy_profile_urls_into_user_previews,
    inject_proxy_urls_into_illust,
    inject_proxy_urls_into_illust_list,
    render_cards_to_markdown,
)

logger = logging.getLogger("pixiv-mcp-server")

READ_ONLY_TOOL = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
)
MUTATING_TOOL = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
)
DESTRUCTIVE_TOOL = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
)

ViewMode = Literal["cards", "raw"]
SearchTarget = Literal["partial_match_for_tags", "exact_match_for_tags", "title_and_caption"]
SearchSort = Literal["date_desc", "date_asc", "popular_desc"]
SearchDuration = Literal["within_last_day", "within_last_week", "within_last_month"]
RestrictMode = Literal["public", "private"]
TaskAction = Literal["status", "cancel"]
UgoiraFormat = Literal["webp", "gif"]
WebPPreset = Literal["default", "picture", "photo", "drawing", "icon", "text"]
GifPreset = Literal[
    "ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"
]
RankingMode = Literal[
    "day",
    "week",
    "month",
    "day_male",
    "day_female",
    "week_original",
    "week_rookie",
    "day_r18",
    "day_male_r18",
    "day_female_r18",
    "week_r18",
    "week_r18g",
]
RUNTIME_SETTING_KEYS = {"download_path", "filename_template", "ugoira_format", "default_limit"}


POSITIONAL_PARAM_NAMES = {
    "search_illust": ("word",),
    "search_user": ("word",),
    "illust_detail": ("illust_id",),
    "illust_related": ("illust_id",),
    "user_bookmarks_illust": ("user_id",),
    "user_following": ("user_id",),
}


def _build_cursor_payload(
    *,
    api_method_name: str,
    args: tuple[Any, ...],
    next_params: Optional[Dict[str, Any]],
    response_key: str,
    view: str,
    limit: int,
    show_nsfw: bool,
    error_message: str,
    not_found_message: str,
    title: str,
) -> Dict[str, Any]:
    return {
        "api_method_name": api_method_name,
        "args": list(args),
        "next_params": next_params,
        "response_key": response_key,
        "view": view,
        "limit": limit,
        "show_nsfw": show_nsfw,
        "error_message": error_message,
        "not_found_message": not_found_message,
        "title": title,
    }


def _build_pagination(
    *,
    cursor: Optional[str],
    has_more: bool,
    remaining_cached_count: int,
    current_offset: Optional[Any] = None,
    next_offset: Optional[Any] = None,
) -> Dict[str, Any]:
    """Build compact pagination metadata without Pixiv's verbose next_url."""
    pagination: Dict[str, Any] = {
        "has_more": has_more,
        "cursor": cursor,
        "remaining_cached_count": remaining_cached_count,
    }
    if current_offset is not None:
        pagination["current_offset"] = current_offset
    if next_offset is not None:
        pagination["next_offset"] = next_offset
    return pagination


def _args_for_cursor_payload(payload: Dict[str, Any], next_params: Dict[str, Any]) -> list[Any]:
    api_method_name = str(payload.get("api_method_name", ""))
    positional_names = POSITIONAL_PARAM_NAMES.get(api_method_name, ())
    if positional_names and all(name in next_params for name in positional_names):
        return []
    args = payload.get("args", [])
    return args if isinstance(args, list) else []


class ToolRegistry:
    """Registers all MCP resources, prompts and tools against an injected runtime."""

    def __init__(self, app_settings: Settings, app_state: PixivState) -> None:
        self.settings = app_settings
        self.state = app_state

    def register(self, mcp: FastMCP) -> FastMCP:
        mcp.resource("pixiv://config")(self.get_server_config)
        mcp.resource("pixiv://tasks")(self.get_download_tasks)

        mcp.prompt()(self.search_prompt)
        mcp.prompt()(self.download_prompt)

        mcp.tool(annotations=READ_ONLY_TOOL)(self.next_page)
        mcp.tool(annotations=MUTATING_TOOL)(self.download)
        mcp.tool(annotations=MUTATING_TOOL)(self.manage_download_tasks)
        mcp.tool(annotations=MUTATING_TOOL)(self.update_setting)
        mcp.tool(annotations=READ_ONLY_TOOL)(ensure_json_serializable(self.search_illust))
        mcp.tool(name="get_illust_detail", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_illust_detail)
        )
        mcp.tool(name="get_illust_related", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_illust_related)
        )
        mcp.tool(name="get_illust_ranking", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_illust_ranking)
        )
        mcp.tool(annotations=READ_ONLY_TOOL)(ensure_json_serializable(self.search_user))
        mcp.tool(name="get_illust_recommended", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_illust_recommended)
        )
        mcp.tool(name="get_trending_tags", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_trending_tags)
        )
        mcp.tool(name="get_follow_illusts", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_follow_illusts)
        )
        mcp.tool(name="get_user_bookmarks", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_user_bookmarks)
        )
        mcp.tool(name="get_user_following", annotations=READ_ONLY_TOOL)(
            ensure_json_serializable(self.get_user_following)
        )
        return mcp

    def _proxy_base(self) -> Optional[str]:
        return build_proxy_base(
            self.state.preview_proxy_enabled,
            self.state.preview_proxy_host,
            self.state.preview_proxy_port,
        )

    def _authentication_error(self) -> Dict[str, Any]:
        return tool_error(
            "此功能需要认证。请在客户端配置 PIXIV_REFRESH_TOKEN 环境变量或确保认证成功。"
        )

    def get_server_config(self) -> str:
        """
        获取当前服务器配置。

        返回 JSON 格式的配置信息，包括下载路径、动图格式、代理设置等。
        """
        config = {
            "download_path": str(self.state.download_path),
            "filename_template": self.state.filename_template,
            "ugoira_format": self.state.ugoira_format,
            "preview_proxy_enabled": self.state.preview_proxy_enabled,
            "preview_proxy_url": (
                f"http://{self.state.preview_proxy_host}:{self.state.preview_proxy_port}/pximg?url=..."
                if self.state.preview_proxy_enabled
                else None
            ),
            "is_authenticated": self.state.is_authenticated,
            "user_id": self.state.user_id,
            "default_limit": self.settings.default_limit,
        }
        return json.dumps(config, ensure_ascii=False, indent=2)

    def get_download_tasks(self) -> str:
        """
        获取当前下载任务状态。

        返回所有活动和最近完成的下载任务信息。
        """
        return json.dumps(self.state.download_tasks, ensure_ascii=False, indent=2, default=str)

    def search_prompt(
        self,
        keyword: str = Field(description="要搜索的关键词"),
        style: str = Field(default="popular", description="搜索风格: popular/recent/r18"),
    ) -> str:
        """生成 Pixiv 搜索提示词"""
        styles = {
            "popular": f"请使用 search_illust 工具搜索与 '{keyword}' 相关的热门插画，按人气排序，展示前10个结果。",
            "recent": f"请使用 search_illust 工具搜索 '{keyword}' 的最新作品，按时间倒序排列。",
            "r18": f"请使用 search_illust 工具搜索 '{keyword}' 的 R-18 作品（需设置 search_r18=true）。",
        }
        return styles.get(style, styles["popular"])

    def download_prompt(self, illust_id: int = Field(description="作品ID")) -> str:
        """生成下载作品的提示词"""
        return f"""请执行以下步骤下载作品 {illust_id}:
1. 首先使用 get_illust_detail 工具查看作品详情
2. 确认作品类型（普通图片/多图/动图）
3. 使用 download 工具下载作品
4. 使用 manage_download_tasks 工具查询下载状态"""

    def _build_list_response(
        self,
        items: list[Any],
        *,
        response_key: str,
        view: str,
        limit: int,
        show_nsfw: bool,
        filtered_count: int,
        pagination: Dict[str, Any],
        not_found_message: str,
        title: str,
    ) -> dict[str, Any]:
        if not items:
            data_key = "cards" if view == "cards" else response_key
            return tool_ok(
                {data_key: []},
                meta={
                    "message": not_found_message,
                    "filtered_count": filtered_count,
                    "pagination": pagination,
                    "view": view,
                },
            )

        if view == "raw":
            data: Dict[str, Any] = {response_key: items}
            if response_key == "illusts":
                data["summary"] = [format_illust_summary(illust) for illust in items]
            elif response_key == "user_previews":
                data["summary"] = [format_user_summary(user) for user in items]
            return tool_ok(
                data,
                meta={
                    "filtered_count": filtered_count,
                    "pagination": pagination,
                    "view": view,
                },
            )

        if response_key == "illusts":
            cards = [_extract_card_from_illust(item) for item in items]
        elif response_key == "user_previews":
            cards = [_extract_card_from_user(item) for item in items]
        else:
            cards = items

        markdown = render_cards_to_markdown(cards, title, show_nsfw, limit)

        return tool_ok(
            {"cards": cards},
            meta={
                "card_count": len(cards),
                "display_count": len(cards),
                "nsfw_filtered": not show_nsfw,
                "filtered_count": filtered_count,
                "pagination": pagination,
                "view": view,
            },
            display_markdown=markdown,
        )

    async def _next_page_from_cache(
        self,
        cache_id: str,
        *,
        cache_offset: int = 0,
        ctx: Optional[Context],
    ) -> dict[str, Any]:
        entry = self.state.get_pagination_cache(cache_id)
        if entry is None:
            return tool_error("分页缓存已过期或不可用，请重新发起原查询。")

        payload = entry.cursor_payload
        required_cursor_keys = {
            "api_method_name",
            "next_params",
            "response_key",
            "view",
            "limit",
            "show_nsfw",
            "error_message",
            "not_found_message",
        }
        if not required_cursor_keys.issubset(payload):
            self.state.drop_pagination_cache(cache_id)
            return tool_error("缓存 cursor 内容缺少必要字段。")

        limit = int(payload["limit"])
        next_params = payload.get("next_params")

        if cache_offset < len(entry.items):
            current_offset = cache_offset
            next_cache_offset = min(cache_offset + limit, len(entry.items))
            page_items = entry.items[cache_offset:next_cache_offset]

            if next_cache_offset < len(entry.items):
                cache_cursor = encode_cursor(
                    {"cache_id": cache_id, "cache_offset": next_cache_offset}
                )
            elif next_params:
                cache_cursor = encode_cursor(payload)
            else:
                cache_cursor = None

            remaining_cached_count = len(entry.items) - next_cache_offset
            pagination = _build_pagination(
                cursor=cache_cursor,
                has_more=bool(cache_cursor),
                remaining_cached_count=remaining_cached_count,
                current_offset=current_offset,
                next_offset=(
                    next_cache_offset
                    if remaining_cached_count
                    else next_params.get("offset")
                    if isinstance(next_params, dict)
                    else None
                ),
            )

            if ctx:
                await ctx.info(
                    f"从本地分页缓存返回 {len(page_items)} 个结果，剩余 {remaining_cached_count} 个"
                )

            return self._build_list_response(
                page_items,
                response_key=str(payload["response_key"]),
                view=str(payload["view"]),
                limit=limit,
                show_nsfw=bool(payload["show_nsfw"]),
                filtered_count=0,
                pagination=pagination,
                not_found_message=str(payload["not_found_message"]),
                title=str(payload.get("title", "作品列表")),
            )

        if not isinstance(next_params, dict) or not next_params:
            return tool_error("分页缓存中没有更多结果。")

        if ctx:
            await ctx.info(f"本地分页缓存已耗尽，使用 Pixiv 分页参数翻页: {next_params}")

        return await self._api_tool_handler(
            str(payload["api_method_name"]),
            *_args_for_cursor_payload(payload, next_params),
            ctx=ctx,
            response_key=str(payload["response_key"]),
            view=str(payload["view"]),
            limit=limit,
            search_r18=bool(payload["show_nsfw"]),
            error_message=str(payload["error_message"]),
            not_found_message=str(payload["not_found_message"]),
            **next_params,
        )

    async def _api_tool_handler(
        self,
        api_method_name: str,
        *args,
        ctx: Optional[Context] = None,
        response_key: str,
        view: str = "cards",
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        error_message: str = "未能获取数据。",
        not_found_message: str = "未找到任何内容。",
        **kwargs,
    ) -> dict[str, Any]:
        """
        通用 API 工具处理器。

        - 调用指定的 API 客户端方法
        - 处理 API 错误
        - 注入代理 URL
        - 根据视图参数决定输出格式
        """
        if not self.state.api_client:
            if ctx:
                await ctx.error("API 客户端尚未初始化")
            return tool_error("API 客户端尚未初始化，请检查认证状态。")

        if limit is None:
            limit = self.settings.default_limit

        if ctx:
            await ctx.debug(f"调用 API: {api_method_name}")

        show_nsfw = kwargs.pop("search_r18", False)
        title = kwargs.pop("title", "作品列表")

        try:
            api_method = getattr(self.state.api_client, api_method_name)
            if offset is not None:
                kwargs["offset"] = offset
            json_result = await api_method(*args, **kwargs)

        except Exception as e:
            logger.error(f"调用 API 方法 {api_method_name} 时出错: {e}", exc_info=True)
            if ctx:
                await ctx.error(f"API 调用失败: {e}")
            return tool_error(f"{error_message}: 调用 API 时发生异常: {e}")

        error = handle_api_error(json_result)
        if error:
            if ctx:
                await ctx.warning(f"API 返回错误: {error}")
            return tool_error(f"{error_message}: {error}")

        next_params = parse_next_url_params(json_result.get("next_url"))
        cursor_payload = _build_cursor_payload(
            api_method_name=api_method_name,
            args=args,
            next_params=next_params,
            response_key=response_key,
            view=view,
            limit=limit,
            show_nsfw=show_nsfw,
            error_message=error_message,
            not_found_message=not_found_message,
            title=title,
        )

        items = json_result.get(response_key, [])
        filtered_count = 0
        if response_key == "illusts" and not show_nsfw:
            visible_items = [item for item in items if not _is_nsfw(item)]
            filtered_count = len(items) - len(visible_items)
            items = visible_items

        proxy_base = self._proxy_base()
        if response_key == "illusts":
            inject_proxy_urls_into_illust_list(items, proxy_base=proxy_base)
        elif response_key == "user_previews":
            inject_proxy_profile_urls_into_user_previews(items, proxy_base=proxy_base)
        elif response_key == "trend_tags":
            inject_proxy_into_trend_tags(items, proxy_base=proxy_base)

        page_items = items[:limit]
        remaining_items = items[limit:]
        if remaining_items:
            cache_id = self.state.create_pagination_cache(remaining_items, cursor_payload)
            cursor = encode_cursor({"cache_id": cache_id})
        elif next_params:
            cursor = encode_cursor(cursor_payload)
        else:
            cursor = None

        pagination = _build_pagination(
            cursor=cursor,
            has_more=bool(remaining_items or next_params),
            remaining_cached_count=len(remaining_items),
            current_offset=offset,
            next_offset=next_params.get("offset") if next_params else None,
        )

        if ctx:
            await ctx.info(f"找到 {len(items)} 个结果，返回 {len(page_items)} 个")

        return self._build_list_response(
            page_items,
            response_key=response_key,
            view=view,
            limit=limit,
            show_nsfw=show_nsfw,
            filtered_count=filtered_count,
            pagination=pagination,
            not_found_message=not_found_message,
            title=title,
        )

    async def next_page(
        self,
        cursor: str = Field(description="上一页响应 meta.pagination.cursor 返回的分页游标"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Fetches the next page of results from an explicit v3 pagination cursor."""
        try:
            payload = decode_cursor(cursor)
        except InvalidCursor as exc:
            return tool_error(str(exc))

        cache_id = payload.get("cache_id")
        if cache_id:
            cache_offset = payload.get("cache_offset", 0)
            if isinstance(cache_offset, bool) or not isinstance(cache_offset, int):
                return tool_error("cache_offset 必须是整数。")
            if cache_offset < 0:
                return tool_error("cache_offset 不能为负数。")
            return await self._next_page_from_cache(str(cache_id), cache_offset=cache_offset, ctx=ctx)

        required_cursor_keys = {
            "api_method_name",
            "next_params",
            "response_key",
            "view",
            "limit",
            "show_nsfw",
            "error_message",
            "not_found_message",
        }
        if not required_cursor_keys.issubset(payload):
            return tool_error("cursor 内容缺少必要字段。")

        next_params = payload.get("next_params")
        if not isinstance(next_params, dict) or not next_params:
            return tool_error("cursor 中没有可用的下一页参数。")

        if ctx:
            await ctx.info(f"使用 Pixiv 返回的分页参数翻页: {next_params}")

        return await self._api_tool_handler(
            str(payload["api_method_name"]),
            *_args_for_cursor_payload(payload, next_params),
            ctx=ctx,
            response_key=str(payload["response_key"]),
            view=str(payload["view"]),
            limit=int(payload["limit"]),
            search_r18=bool(payload["show_nsfw"]),
            error_message=str(payload["error_message"]),
            not_found_message=str(payload["not_found_message"]),
            **next_params,
        )

    async def download(
        self,
        illust_id: Optional[int] = Field(default=None, description="单个作品ID"),
        illust_ids: Optional[List[int]] = Field(
            default=None, description="作品ID列表，用于批量下载"
        ),
        webp_quality: int = Field(default=80, ge=1, le=100, description="WebP输出质量(1-100)"),
        webp_preset: WebPPreset = Field(
            default="default", description="WebP预设(default/picture/photo/drawing/icon/text)"
        ),
        webp_lossless: bool = Field(default=False, description="是否使用无损WebP"),
        gif_preset: GifPreset = Field(
            default="ultrafast",
            description="兼容旧客户端保留；当前 FFmpeg GIF 编码器不使用 preset",
        ),
        gif_fps: Optional[int] = Field(
            default=None, gt=0, le=240, description="GIF帧率，None表示使用原始帧率"
        ),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """
        Downloads one or more artworks by their IDs asynchronously in the background.
        Returns task IDs for tracking progress via `manage_download_tasks`.
        """
        if not illust_id and not illust_ids:
            return tool_error("必须提供 illust_id (单个ID) 或 illust_ids (ID列表) 参数之一。")

        id_list = []
        if illust_id:
            id_list.append(illust_id)
        if illust_ids:
            id_list.extend(illust_ids)

        unique_ids = sorted(list(set(id_list)))
        total = len(unique_ids)

        if ctx:
            await ctx.info(f"开始创建 {total} 个下载任务")

        options = DownloadOptions(
            webp_quality=webp_quality,
            webp_preset=webp_preset,
            webp_lossless=webp_lossless,
            gif_preset=gif_preset,
            gif_fps=gif_fps,
        )
        task_ids = self.state.download_service.create_tasks(unique_ids, options)

        for i, an_id in enumerate(unique_ids):
            if ctx:
                await ctx.report_progress(
                    progress=(i + 1) / total,
                    total=1.0,
                    message=f"创建任务 {i + 1}/{total}: ID {an_id}",
                )

        return tool_ok(
            {"task_ids": task_ids},
            meta={
                "created_count": total,
                "message": f"已成功为 {total} 个作品创建下载任务。请使用 manage_download_tasks 工具查询进度。",
            },
        )

    async def manage_download_tasks(
        self,
        task_id: Optional[str] = Field(default=None, description="单个任务ID"),
        task_ids: Optional[List[str]] = Field(default=None, description="任务ID列表"),
        action: TaskAction = Field(
            default="status", description="操作类型: status(查询状态) 或 cancel(取消任务)"
        ),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """
        Manages download tasks.
        - action='status': Query status of tasks. Shows 10 most recent if no ID provided.
        - action='cancel': Cancel queued or downloading tasks.
        """
        id_list = []
        if task_id:
            id_list.append(task_id)
        if task_ids:
            id_list.extend(task_ids)

        if action == "status":
            if not id_list:
                recent_tasks = self.state.download_service.recent_tasks()
                if not recent_tasks:
                    return tool_ok({"tasks": {}}, meta={"message": "当前没有活动的下载任务。"})
                return tool_ok({"tasks": recent_tasks})

            return tool_ok({"tasks": self.state.download_service.get_tasks(id_list)})

        if action == "cancel":
            if not id_list:
                return tool_error("必须提供 task_id 或 task_ids 来取消任务。")

            cancel_result = self.state.download_service.cancel_tasks(id_list)

            if ctx:
                await ctx.info(
                    "取消操作完成: "
                    f"{cancel_result['cancelled_count']} 个成功, "
                    f"{cancel_result['not_found_count']} 个未找到"
                )

            return tool_ok(
                {"results": cancel_result["results"]},
                meta={
                    "cancelled_count": cancel_result["cancelled_count"],
                    "not_found_count": cancel_result["not_found_count"],
                    "message": "操作完成。"
                    f"成功取消 {cancel_result['cancelled_count']} 个任务，"
                    f"{cancel_result['not_found_count']} 个任务未找到。",
                },
            )

        return tool_error(
            f"不支持的操作: '{action}'",
            meta={"supported_actions": ["status", "cancel"]},
        )

    async def update_setting(
        self,
        key: Literal[
            "download_path", "filename_template", "ugoira_format", "default_limit"
        ] = Field(description="允许运行时更新的配置项名称"),
        value: Any = Field(description="新的配置值"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """
        Updates the server configuration at runtime.
        Valid keys include: download_path, filename_template, ugoira_format, default_limit, etc.
        """
        if key not in RUNTIME_SETTING_KEYS:
            return tool_error(
                f"配置项 '{key}' 不允许在运行时通过 MCP 修改。",
                meta={"supported_keys": sorted(RUNTIME_SETTING_KEYS)},
            )

        if not hasattr(self.settings, key):
            supported_keys = list(self.settings.model_fields.keys())
            return tool_error(f"不支持的配置项: '{key}'", meta={"supported_keys": supported_keys})

        candidate_settings = self.settings.model_dump()
        candidate_settings[key] = value
        try:
            validated_settings = self.settings.__class__.model_validate(candidate_settings)
            validated_value = getattr(validated_settings, key)
        except ValidationError as exc:
            if key == "ugoira_format":
                return tool_error(
                    f"不支持的动图格式 '{value}'",
                    meta={"supported_formats": ["webp", "gif"]},
                )
            detail = exc.errors()[0].get("msg", "值无效")
            return tool_error(f"配置项 '{key}' 的值无效: {detail}")

        if key == "ugoira_format":
            validated_value = str(validated_value).lower()

        if key == "filename_template":
            try:
                validated_value.format(author="Artist", title="Title", id=1)
            except (IndexError, KeyError, ValueError) as exc:
                return tool_error(f"文件名模板无效: {exc}")

        if key == "download_path":
            try:
                await asyncio.to_thread(Path(validated_value).mkdir, parents=True, exist_ok=True)
            except Exception as e:
                return tool_error(f"无法创建下载路径: {e}")

        try:
            old_value = getattr(self.settings, key, None)
            setattr(self.state, key, validated_value)
            setattr(self.settings, key, validated_value)

            if ctx:
                await ctx.info(f"配置已更新: {key} = {validated_value}")

            logger.info(f"配置项 '{key}' 已更新为: {validated_value}")
            return tool_ok(
                {"key": key, "old_value": old_value, "new_value": validated_value},
                meta={
                    "message": f"配置 '{key}' 已成功更新。",
                    "restart_required": False,
                },
            )
        except Exception as e:
            logger.error(f"更新配置项 '{key}' 失败: {e}")
            return tool_error(f"更新配置时发生未知错误: {e}")

    async def search_illust(
        self,
        word: str = Field(description="搜索关键词"),
        search_target: SearchTarget = Field(
            default="partial_match_for_tags", description="搜索目标"
        ),
        sort: SearchSort = Field(default="date_desc", description="排序方式"),
        duration: Optional[SearchDuration] = Field(default=None, description="时间范围"),
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        search_r18: bool = Field(default=False, description="是否包含R-18内容"),
        view: ViewMode = Field(
            default="cards", description="输出格式: cards(Markdown卡片) 或 raw(原始JSON)"
        ),
        limit: Optional[int] = Field(
            default=None,
            ge=1,
            le=100,
            description="返回结果数量限制；不填时使用当前 default_limit",
        ),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Searches for illustrations by keyword. You can choose whether to include R-18 content."""
        if ctx:
            await ctx.info(f"搜索: {word}" + (" (R-18)" if search_r18 else ""))

        search_word = f"{word} R-18" if search_r18 else word
        return await self._api_tool_handler(
            "search_illust",
            search_word,
            ctx=ctx,
            search_target=search_target,
            sort=sort,
            duration=duration,
            offset=offset,
            response_key="illusts",
            view=view,
            limit=limit,
            search_r18=search_r18,
            error_message=f"搜索 '{search_word}' 失败",
            not_found_message=f"未能找到与 '{search_word}' 相关的插画。",
        )

    async def get_illust_detail(
        self,
        illust_id: int = Field(description="作品ID"),
        view: ViewMode = Field(default="cards", description="输出格式: cards 或 raw"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Retrieves detailed information for a single illustration."""
        if ctx:
            await ctx.info(f"获取作品详情: {illust_id}")

        if not self.state.api_client:
            return tool_error("API 客户端尚未初始化，请检查认证状态。")

        json_result = await self.state.api_client.illust_detail(illust_id)
        error = handle_api_error(json_result)
        if error:
            return tool_error(error)

        illust = json_result.get("illust", {})
        if not illust:
            return tool_ok({"illust": None}, meta={"message": "未找到该作品的详细信息。"})

        inject_proxy_urls_into_illust(illust, proxy_base=self._proxy_base())

        if view == "raw":
            return tool_ok({"illust": illust}, meta={"view": view})

        card = _extract_card_from_illust(illust)
        markdown = render_cards_to_markdown(
            [card], f"作品详情: {illust.get('title')}", show_nsfw=True, max_items=1
        )
        return tool_ok({"illust": card}, meta={"view": view}, display_markdown=markdown)

    async def get_illust_related(
        self,
        illust_id: int = Field(description="作品ID"),
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Gets recommended artworks related to the specified illustration."""
        if ctx:
            await ctx.info(f"获取相关推荐: {illust_id}")

        return await self._api_tool_handler(
            "illust_related",
            illust_id,
            ctx=ctx,
            offset=offset,
            response_key="illusts",
            view=view,
            limit=limit,
            search_r18=show_r18,
            error_message=f"获取插画 {illust_id} 的相关推荐失败",
            not_found_message=f"找不到与插画 {illust_id} 相关的推荐。",
        )

    async def get_illust_ranking(
        self,
        mode: RankingMode = Field(default="day", description="排行榜类型"),
        date: Optional[str] = Field(default=None, description="日期，格式: YYYY-MM-DD"),
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Retrieves the illustration rankings."""
        if ctx:
            await ctx.info(f"获取排行榜: {mode}" + (f" ({date})" if date else ""))

        return await self._api_tool_handler(
            "illust_ranking",
            ctx=ctx,
            mode=mode,
            date=date,
            offset=offset,
            response_key="illusts",
            view=view,
            limit=limit,
            search_r18=show_r18,
            error_message=f"获取 '{mode}' 排行榜失败",
            not_found_message=f"找不到模式为 '{mode}' 的排行榜结果。",
        )

    async def search_user(
        self,
        word: str = Field(description="搜索关键词（用户名）"),
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Searches for users."""
        if ctx:
            await ctx.info(f"搜索用户: {word}")

        return await self._api_tool_handler(
            "search_user",
            word,
            ctx=ctx,
            offset=offset,
            response_key="user_previews",
            view=view,
            limit=limit,
            error_message=f"搜索用户 '{word}' 失败",
            not_found_message=f"未能找到名为 '{word}' 的用户。",
        )

    async def get_illust_recommended(
        self,
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Fetches official recommended illustrations (Authentication required)."""
        if not self.state.is_authenticated:
            return self._authentication_error()
        if ctx:
            await ctx.info("获取官方推荐")

        return await self._api_tool_handler(
            "illust_recommended",
            ctx=ctx,
            offset=offset,
            response_key="illusts",
            view=view,
            limit=limit,
            search_r18=show_r18,
            error_message="获取官方推荐失败",
            not_found_message="暂无推荐内容。",
        )

    async def get_trending_tags(
        self,
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Gets the current trending tags."""
        if ctx:
            await ctx.info("获取热门标签")

        if not self.state.api_client:
            return tool_error("API 客户端尚未初始化，请检查认证状态。")

        json_result = await self.state.api_client.trending_tags_illust()
        error = handle_api_error(json_result)
        if error:
            return tool_error(error)

        trend_tags = json_result.get("trend_tags", [])
        if not trend_tags:
            return tool_ok({"tags": []}, meta={"message": "无法获取热门标签。"})

        inject_proxy_into_trend_tags(trend_tags, proxy_base=self._proxy_base())
        summarized_tags = [
            {"tag": tag.get("tag"), "translated_name": tag.get("translated_name")}
            for tag in trend_tags
        ]

        tag_list = [
            f"- {tag.get('tag')} (翻译: {tag.get('translated_name', '无')})"
            for tag in summarized_tags
        ]
        return tool_ok({"tags": summarized_tags}, display_markdown="\n".join(tag_list))

    async def get_follow_illusts(
        self,
        restrict: RestrictMode = Field(default="public", description="可见性: public 或 private"),
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Fetches the latest works from followed artists (Authentication required)."""
        if not self.state.is_authenticated:
            return self._authentication_error()
        if ctx:
            await ctx.info("获取关注动态")

        return await self._api_tool_handler(
            "illust_follow",
            ctx=ctx,
            restrict=restrict,
            offset=offset,
            response_key="illusts",
            view=view,
            limit=limit,
            search_r18=show_r18,
            error_message="获取关注动态失败",
            not_found_message="您的关注动态中暂时没有新作品。",
        )

    async def get_user_bookmarks(
        self,
        user_id_to_check: Optional[int] = Field(
            default=None, description="要查询的用户ID，不填则查询自己"
        ),
        restrict: RestrictMode = Field(default="public", description="可见性: public 或 private"),
        tag: Optional[str] = Field(default=None, description="按标签筛选"),
        max_bookmark_id: Optional[int] = Field(default=None, description="分页用的最大收藏ID"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Retrieves a user's bookmark list (Authentication required)."""
        if not self.state.is_authenticated:
            return self._authentication_error()

        target_user_id = user_id_to_check if user_id_to_check is not None else self.state.user_id
        if target_user_id is None:
            return tool_error("查询自己的收藏时，需要先认证以获取用户ID。")

        if ctx:
            await ctx.info(f"获取用户 {target_user_id} 的收藏")

        return await self._api_tool_handler(
            "user_bookmarks_illust",
            target_user_id,
            ctx=ctx,
            restrict=restrict,
            tag=tag,
            max_bookmark_id=max_bookmark_id,
            response_key="illusts",
            view=view,
            limit=limit,
            search_r18=show_r18,
            error_message=f"获取用户 {target_user_id} 的收藏失败",
            not_found_message=f"找不到用户 {target_user_id} 的收藏。",
        )

    async def get_user_following(
        self,
        user_id_to_check: Optional[int] = Field(
            default=None, description="要查询的用户ID，不填则查询自己"
        ),
        restrict: RestrictMode = Field(default="public", description="可见性: public 或 private"),
        offset: int = Field(default=0, ge=0, description="分页偏移量"),
        view: ViewMode = Field(default="cards", description="输出格式"),
        limit: Optional[int] = Field(
            default=None, ge=1, le=100, description="返回数量；不填时使用当前 default_limit"
        ),
        ctx: Context[ServerSession, object] = None,
    ) -> dict[str, Any]:
        """Retrieves a user's following list (Authentication required)."""
        if not self.state.is_authenticated:
            return self._authentication_error()

        target_user_id = user_id_to_check if user_id_to_check is not None else self.state.user_id
        if target_user_id is None:
            return tool_error("查询自己的关注列表时，需要先认证以获取用户ID。")

        if ctx:
            await ctx.info(f"获取用户 {target_user_id} 的关注列表")

        return await self._api_tool_handler(
            "user_following",
            target_user_id,
            ctx=ctx,
            restrict=restrict,
            offset=offset,
            response_key="user_previews",
            view=view,
            limit=limit,
            error_message=f"获取用户 {target_user_id} 的关注列表失败",
            not_found_message=f"用户 {target_user_id} 没有关注任何人。",
        )


def create_server(
    app_settings: Settings = default_settings, app_state: Optional[PixivState] = None
) -> FastMCP:
    """Create a FastMCP server from explicit settings and runtime state."""
    resolved_state = app_state or PixivState(app_settings)
    server = FastMCP("pixiv-server")
    registry = ToolRegistry(app_settings, resolved_state)
    registry.register(server)
    server_with_runtime: Any = server
    server_with_runtime.pixiv_registry = registry
    server_with_runtime.pixiv_state = resolved_state
    return server


settings = default_settings
state = default_state
mcp = create_server(settings, state)
_mcp_with_runtime: Any = mcp
_default_registry: ToolRegistry = _mcp_with_runtime.pixiv_registry

# Backwards-compatible module-level callables for tests and direct imports.
get_server_config = _default_registry.get_server_config
get_download_tasks = _default_registry.get_download_tasks
search_prompt = _default_registry.search_prompt
download_prompt = _default_registry.download_prompt
_api_tool_handler = _default_registry._api_tool_handler
next_page = _default_registry.next_page
download = _default_registry.download
manage_download_tasks = _default_registry.manage_download_tasks
update_setting = _default_registry.update_setting
search_illust = _default_registry.search_illust
get_illust_detail = _default_registry.get_illust_detail
get_illust_related = _default_registry.get_illust_related
get_illust_ranking = _default_registry.get_illust_ranking
search_user = _default_registry.search_user
get_illust_recommended = _default_registry.get_illust_recommended
get_trending_tags = _default_registry.get_trending_tags
get_follow_illusts = _default_registry.get_follow_illusts
get_user_bookmarks = _default_registry.get_user_bookmarks
get_user_following = _default_registry.get_user_following
