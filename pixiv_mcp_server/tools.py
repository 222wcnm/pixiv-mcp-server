"""
Pixiv MCP Server Tools

FastMCP 工具定义，符合 MCP 最佳实践：
- 使用 Context 注入进行日志和进度报告
- 使用 Pydantic Field 添加参数描述和验证
- 定义 Resources 和 Prompts 扩展功能
"""

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession
from mcp.types import ToolAnnotations
from pydantic import Field

from .config import settings
from .downloader import _background_download_single
from .state import state
from .utils import (
    _extract_card_from_illust,
    _extract_card_from_user,
    ensure_json_serializable,
    format_illust_summary,
    format_user_summary,
    handle_api_error,
    inject_proxy_into_trend_tags,
    inject_proxy_profile_urls_into_user_previews,
    inject_proxy_urls_into_illust,
    inject_proxy_urls_into_illust_list,
    render_cards_to_markdown,
    require_authentication,
)

logger = logging.getLogger("pixiv-mcp-server")
mcp = FastMCP("pixiv-server")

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


# ========================= Resources =========================


@mcp.resource("pixiv://config")
def get_server_config() -> str:
    """
    获取当前服务器配置。

    返回 JSON 格式的配置信息，包括下载路径、动图格式、代理设置等。
    """
    config = {
        "download_path": str(state.download_path),
        "filename_template": state.filename_template,
        "ugoira_format": state.ugoira_format,
        "preview_proxy_enabled": state.preview_proxy_enabled,
        "preview_proxy_url": f"http://{state.preview_proxy_host}:{state.preview_proxy_port}/pximg?url=..."
        if state.preview_proxy_enabled
        else None,
        "is_authenticated": state.is_authenticated,
        "user_id": state.user_id,
        "default_limit": settings.default_limit,
    }
    return json.dumps(config, ensure_ascii=False, indent=2)


@mcp.resource("pixiv://tasks")
def get_download_tasks() -> str:
    """
    获取当前下载任务状态。

    返回所有活动和最近完成的下载任务信息。
    """
    return json.dumps(state.download_tasks, ensure_ascii=False, indent=2, default=str)


# ========================= Prompts =========================


@mcp.prompt()
def search_prompt(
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


@mcp.prompt()
def download_prompt(illust_id: int = Field(description="作品ID")) -> str:
    """生成下载作品的提示词"""
    return f"""请执行以下步骤下载作品 {illust_id}:
1. 首先使用 get_illust_detail 工具查看作品详情
2. 确认作品类型（普通图片/多图/动图）
3. 使用 download 工具下载作品
4. 使用 manage_download_tasks 工具查询下载状态"""


# ========================= Helper Functions =========================


def _build_pagination(
    json_result: Dict[str, Any], offset: Optional[int], limit: int
) -> Dict[str, Any]:
    """Build an explicit pagination object from a Pixiv API response."""
    next_url = json_result.get("next_url")
    pagination: Dict[str, Any] = {
        "next_url": next_url,
        "has_more": bool(next_url),
    }
    if offset is not None:
        pagination["current_offset"] = offset
        pagination["next_offset"] = offset + limit if next_url else None
    return pagination


async def _api_tool_handler(
    api_method_name: str,
    *args,
    ctx: Optional[Context] = None,
    response_key: str,
    view: str = "cards",
    limit: int = settings.default_limit,
    offset: Optional[int] = None,
    error_message: str = "未能获取数据。",
    not_found_message: str = "未找到任何内容。",
    **kwargs,
) -> dict:
    """
    通用 API 工具处理器。

    - 调用指定的 API 客户端方法
    - 处理 API 错误
    - 注入代理 URL
    - 根据视图参数决定输出格式
    """
    if not state.api_client:
        if ctx:
            await ctx.error("API 客户端尚未初始化")
        return {"ok": False, "error": "API 客户端尚未初始化，请检查认证状态。"}

    # 日志记录
    if ctx:
        await ctx.debug(f"调用 API: {api_method_name}")

    # 提取内部使用的参数，不传递给 API
    show_nsfw = kwargs.pop("search_r18", False)

    # 调用 API
    try:
        api_method = getattr(state.api_client, api_method_name)
        if offset is not None:
            kwargs["offset"] = offset
        json_result = await api_method(*args, **kwargs)

        # 保存本次调用上下文，用于分页
        state.last_api_call = {
            "api_method_name": api_method_name,
            "args": args,
            "kwargs": kwargs,
            "response_key": response_key,
            "error_message": error_message,
            "not_found_message": not_found_message,
        }
    except Exception as e:
        logger.error(f"调用 API 方法 {api_method_name} 时出错: {e}", exc_info=True)
        if ctx:
            await ctx.error(f"API 调用失败: {e}")
        return {"ok": False, "error": f"{error_message}: 调用 API 时发生异常: {e}"}

    # 统一错误处理
    error = handle_api_error(json_result)
    if error:
        if ctx:
            await ctx.warning(f"API 返回错误: {error}")
        return {"ok": False, "error": f"{error_message}: {error}"}

    # 提取数据
    items = json_result.get(response_key, [])
    if not items:
        return {
            "ok": True,
            "cards": [],
            "message": not_found_message,
            "pagination": _build_pagination(json_result, offset=offset, limit=limit),
        }

    # 注入代理 URL
    if response_key == "illusts":
        inject_proxy_urls_into_illust_list(items)
    elif response_key == "user_previews":
        inject_proxy_profile_urls_into_user_previews(items)
    elif response_key == "trend_tags":
        inject_proxy_into_trend_tags(items)

    # 根据视图参数决定输出
    if view == "raw":
        result = {
            "ok": True,
            response_key: items,
            "next": json_result.get("next_url"),
            "pagination": _build_pagination(json_result, offset=offset, limit=limit),
        }
        if response_key == "illusts":
            result["summary"] = [format_illust_summary(illust) for illust in items]
        elif response_key == "user_previews":
            result["summary"] = [format_user_summary(user) for user in items]
        return result
    else:
        title = kwargs.get("title", "作品列表")
        # show_nsfw 已在函数开头通过 kwargs.pop('search_r18', False) 提取

        if response_key == "illusts":
            cards = [_extract_card_from_illust(item) for item in items]
        elif response_key == "user_previews":
            cards = [_extract_card_from_user(item) for item in items]
        else:
            cards = items

        markdown = render_cards_to_markdown(cards, title, show_nsfw, limit)

        if ctx:
            await ctx.info(f"找到 {len(items)} 个结果，显示 {min(len(items), limit)} 个")

        return {
            "ok": True,
            "cards": cards,
            "markdown": markdown,
            "card_count": len(items),
            "display_count": min(len(items), limit),
            "nsfw_filtered": not show_nsfw,
            "pagination": _build_pagination(json_result, offset=offset, limit=limit),
        }


# ========================= Tools =========================


@mcp.tool(annotations=READ_ONLY_TOOL)
async def next_page(ctx: Context[ServerSession, object] = None) -> dict:
    """Fetches the next page of results from the previous command."""
    if not state.last_api_call:
        return {"ok": False, "error": "没有可供翻页的上一条指令。"}

    last_call = state.last_api_call
    api_method_name = last_call["api_method_name"]
    args = last_call["args"]
    kwargs = last_call["kwargs"].copy()

    current_offset = kwargs.get("offset", 0)
    limit = kwargs.get("limit", settings.default_limit)
    new_offset = current_offset + limit
    kwargs["offset"] = new_offset

    if ctx:
        await ctx.info(f"翻页: offset {current_offset} -> {new_offset}")

    return await _api_tool_handler(
        api_method_name,
        *args,
        ctx=ctx,
        response_key=last_call["response_key"],
        error_message=last_call["error_message"],
        not_found_message=last_call["not_found_message"],
        **kwargs,
    )


@mcp.tool(annotations=MUTATING_TOOL)
async def download(
    illust_id: Optional[int] = Field(default=None, description="单个作品ID"),
    illust_ids: Optional[List[int]] = Field(default=None, description="作品ID列表，用于批量下载"),
    webp_quality: int = Field(default=80, ge=1, le=100, description="WebP输出质量(1-100)"),
    webp_preset: WebPPreset = Field(
        default="default", description="WebP预设(default/picture/photo/drawing/icon/text)"
    ),
    webp_lossless: bool = Field(default=False, description="是否使用无损WebP"),
    gif_preset: GifPreset = Field(default="ultrafast", description="GIF编码预设"),
    gif_fps: Optional[int] = Field(default=None, description="GIF帧率，None表示使用原始帧率"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """
    Downloads one or more artworks by their IDs asynchronously in the background.
    Returns task IDs for tracking progress via `manage_download_tasks`.
    """
    if not illust_id and not illust_ids:
        return {
            "ok": False,
            "error": "必须提供 illust_id (单个ID) 或 illust_ids (ID列表) 参数之一。",
        }

    id_list = []
    if illust_id:
        id_list.append(illust_id)
    if illust_ids:
        id_list.extend(illust_ids)

    unique_ids = sorted(list(set(id_list)))
    task_ids = []
    total = len(unique_ids)

    if ctx:
        await ctx.info(f"开始创建 {total} 个下载任务")

    for i, an_id in enumerate(unique_ids):
        task_id = f"task_{uuid.uuid4()}"
        task_ids.append(task_id)
        state.download_tasks[task_id] = {
            "illust_id": an_id,
            "status": "queued",
            "message": "任务已创建，正在等待调度。",
        }
        asyncio.create_task(
            _background_download_single(
                task_id=task_id,
                illust_id=an_id,
                webp_quality=webp_quality,
                webp_preset=webp_preset,
                webp_lossless=webp_lossless,
                gif_preset=gif_preset,
                gif_fps=gif_fps,
            )
        )

        # 报告进度
        if ctx:
            await ctx.report_progress(
                progress=(i + 1) / total, total=1.0, message=f"创建任务 {i + 1}/{total}: ID {an_id}"
            )

    return {
        "ok": True,
        "message": f"已成功为 {total} 个作品创建下载任务。请使用 manage_download_tasks 工具查询进度。",
        "task_ids": task_ids,
    }


@mcp.tool(annotations=MUTATING_TOOL)
async def manage_download_tasks(
    task_id: Optional[str] = Field(default=None, description="单个任务ID"),
    task_ids: Optional[List[str]] = Field(default=None, description="任务ID列表"),
    action: TaskAction = Field(
        default="status", description="操作类型: status(查询状态) 或 cancel(取消任务)"
    ),
    ctx: Context[ServerSession, object] = None,
) -> dict:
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
            recent_tasks = dict(
                sorted(
                    state.download_tasks.items(),
                    key=lambda item: item[1].get("updated_at", 0),
                    reverse=True,
                )[:10]
            )
            if not recent_tasks:
                return {"ok": True, "tasks": {}, "message": "当前没有活动的下载任务。"}
            return {"ok": True, "tasks": recent_tasks}

        results = {}
        for an_id in id_list:
            results[an_id] = state.download_tasks.get(
                an_id, {"status": "not_found", "message": "未找到指定的任务ID。"}
            )
        return {"ok": True, "tasks": results}

    elif action == "cancel":
        if not id_list:
            return {"ok": False, "error": "必须提供 task_id 或 task_ids 来取消任务。"}

        cancelled_count = 0
        not_found_count = 0
        results = {}

        for an_id in id_list:
            task = state.download_tasks.get(an_id)
            if not task:
                not_found_count += 1
                results[an_id] = {"status": "not_found"}
                continue

            if task["status"] in ["queued", "downloading"]:
                task["status"] = "cancelled"
                task["message"] = "任务已被用户取消。"
                cancelled_count += 1
                results[an_id] = {"status": "cancelled"}
            else:
                results[an_id] = {
                    "status": task["status"],
                    "message": "任务已完成或失败，无法取消。",
                }

        if ctx:
            await ctx.info(f"取消操作完成: {cancelled_count} 个成功, {not_found_count} 个未找到")

        return {
            "ok": True,
            "message": f"操作完成。成功取消 {cancelled_count} 个任务，{not_found_count} 个任务未找到。",
            "results": results,
        }

    else:
        return {
            "ok": False,
            "error": f"不支持的操作: '{action}'",
            "supported_actions": ["status", "cancel"],
        }


@mcp.tool(annotations=MUTATING_TOOL)
async def update_setting(
    key: Literal["download_path", "filename_template", "ugoira_format", "default_limit"] = Field(
        description="允许运行时更新的配置项名称"
    ),
    value: Any = Field(description="新的配置值"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """
    Updates the server configuration at runtime.
    Valid keys include: download_path, filename_template, ugoira_format, default_limit, etc.
    """
    if key not in RUNTIME_SETTING_KEYS:
        return {
            "ok": False,
            "error": f"配置项 '{key}' 不允许在运行时通过 MCP 修改。",
            "supported_keys": sorted(RUNTIME_SETTING_KEYS),
        }

    if not hasattr(settings, key):
        supported_keys = list(settings.model_fields.keys())
        return {"ok": False, "error": f"不支持的配置项: '{key}'", "supported_keys": supported_keys}

    expected_type = settings.model_fields[key].annotation

    try:
        validated_value = settings.model_validate({key: value}).__getattribute__(key)
    except Exception:
        try:
            if expected_type is bool and isinstance(value, str):
                validated_value = value.lower() in ("true", "1", "yes")
            else:
                validated_value = expected_type(value)
        except (TypeError, ValueError):
            return {
                "ok": False,
                "error": f"配置项 '{key}' 的值类型错误。期望: {expected_type.__name__}",
            }

    if key == "ugoira_format":
        supported_formats = ["webp", "gif"]
        if str(validated_value).lower() not in supported_formats:
            return {
                "ok": False,
                "error": f"不支持的动图格式 '{validated_value}'",
                "supported_formats": supported_formats,
            }
        validated_value = str(validated_value).lower()

    if key == "download_path":
        try:
            await asyncio.to_thread(Path(validated_value).mkdir, parents=True, exist_ok=True)
        except Exception as e:
            return {"ok": False, "error": f"无法创建下载路径: {e}"}

    try:
        old_value = getattr(settings, key, None)
        setattr(state, key, validated_value)
        setattr(settings, key, validated_value)

        if ctx:
            await ctx.info(f"配置已更新: {key} = {validated_value}")

        logger.info(f"配置项 '{key}' 已更新为: {validated_value}")
        return {
            "ok": True,
            "message": f"配置 '{key}' 已成功更新。",
            "key": key,
            "old_value": old_value,
            "new_value": validated_value,
            "restart_required": False,
        }
    except Exception as e:
        logger.error(f"更新配置项 '{key}' 失败: {e}")
        return {"ok": False, "error": f"更新配置时发生未知错误: {e}"}


@mcp.tool(annotations=READ_ONLY_TOOL)
@ensure_json_serializable
async def search_illust(
    word: str = Field(description="搜索关键词"),
    search_target: SearchTarget = Field(default="partial_match_for_tags", description="搜索目标"),
    sort: SearchSort = Field(default="date_desc", description="排序方式"),
    duration: Optional[SearchDuration] = Field(default=None, description="时间范围"),
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    search_r18: bool = Field(default=False, description="是否包含R-18内容"),
    view: ViewMode = Field(
        default="cards", description="输出格式: cards(Markdown卡片) 或 raw(原始JSON)"
    ),
    limit: int = Field(
        default=settings.default_limit, ge=1, le=100, description="返回结果数量限制"
    ),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Searches for illustrations by keyword. You can choose whether to include R-18 content."""
    if ctx:
        await ctx.info(f"搜索: {word}" + (" (R-18)" if search_r18 else ""))

    search_word = f"{word} R-18" if search_r18 else word
    return await _api_tool_handler(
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


@mcp.tool(name="get_illust_detail", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
async def get_illust_detail(
    illust_id: int = Field(description="作品ID"),
    view: ViewMode = Field(default="cards", description="输出格式: cards 或 raw"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Retrieves detailed information for a single illustration."""
    if ctx:
        await ctx.info(f"获取作品详情: {illust_id}")

    json_result = await state.api_client.illust_detail(illust_id)
    error = handle_api_error(json_result)
    if error:
        return {"ok": False, "error": error}

    illust = json_result.get("illust", {})
    if not illust:
        return {"ok": True, "message": "未找到该作品的详细信息。"}

    inject_proxy_urls_into_illust(illust)

    if view == "raw":
        return {"ok": True, "illust": illust, "data": {"illust": illust}}
    else:
        card = _extract_card_from_illust(illust)
        markdown = render_cards_to_markdown(
            [card], f"作品详情: {illust.get('title')}", show_nsfw=True, max_items=1
        )
        return {"ok": True, "illust": card, "data": {"illust": card}, "markdown": markdown}


@mcp.tool(name="get_illust_related", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
async def get_illust_related(
    illust_id: int = Field(description="作品ID"),
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Gets recommended artworks related to the specified illustration."""
    if ctx:
        await ctx.info(f"获取相关推荐: {illust_id}")

    return await _api_tool_handler(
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


@mcp.tool(name="get_illust_ranking", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
async def get_illust_ranking(
    mode: RankingMode = Field(default="day", description="排行榜类型"),
    date: Optional[str] = Field(default=None, description="日期，格式: YYYY-MM-DD"),
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Retrieves the illustration rankings."""
    if ctx:
        await ctx.info(f"获取排行榜: {mode}" + (f" ({date})" if date else ""))

    return await _api_tool_handler(
        "illust_ranking",
        ctx=ctx,
        mode=mode,
        date=date,
        offset=offset,
        response_key="illusts",
        view=view,
        limit=limit,
        search_r18=show_r18,  # 传递给 handler 以控制 NSFW 过滤
        error_message=f"获取 '{mode}' 排行榜失败",
        not_found_message=f"找不到模式为 '{mode}' 的排行榜结果。",
    )


@mcp.tool(annotations=READ_ONLY_TOOL)
@ensure_json_serializable
async def search_user(
    word: str = Field(description="搜索关键词（用户名）"),
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Searches for users."""
    if ctx:
        await ctx.info(f"搜索用户: {word}")

    return await _api_tool_handler(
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


@mcp.tool(name="get_illust_recommended", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
@require_authentication
async def get_illust_recommended(
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Fetches official recommended illustrations (Authentication required)."""
    if ctx:
        await ctx.info("获取官方推荐")

    return await _api_tool_handler(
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


@mcp.tool(name="get_trending_tags", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
async def get_trending_tags(
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Gets the current trending tags."""
    if ctx:
        await ctx.info("获取热门标签")

    json_result = await state.api_client.trending_tags_illust()
    error = handle_api_error(json_result)
    if error:
        return {"ok": False, "error": error}

    trend_tags = json_result.get("trend_tags", [])
    if not trend_tags:
        return {"ok": True, "tags": [], "message": "无法获取热门标签。"}

    summarized_tags = [
        {"tag": tag.get("tag"), "translated_name": tag.get("translated_name")} for tag in trend_tags
    ]

    tag_list = [
        f"- {tag.get('tag')} (翻译: {tag.get('translated_name', '无')})" for tag in summarized_tags
    ]
    return {"ok": True, "tags": summarized_tags, "summary": "\n".join(tag_list)}


@mcp.tool(name="get_follow_illusts", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
@require_authentication
async def get_follow_illusts(
    restrict: RestrictMode = Field(default="public", description="可见性: public 或 private"),
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Fetches the latest works from followed artists (Authentication required)."""
    if ctx:
        await ctx.info("获取关注动态")

    return await _api_tool_handler(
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


@mcp.tool(name="get_user_bookmarks", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
@require_authentication
async def get_user_bookmarks(
    user_id_to_check: Optional[int] = Field(
        default=None, description="要查询的用户ID，不填则查询自己"
    ),
    restrict: RestrictMode = Field(default="public", description="可见性: public 或 private"),
    tag: Optional[str] = Field(default=None, description="按标签筛选"),
    max_bookmark_id: Optional[int] = Field(default=None, description="分页用的最大收藏ID"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    show_r18: bool = Field(default=False, description="是否在结果中显示 R-18 内容（默认过滤）"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Retrieves a user's bookmark list (Authentication required)."""
    target_user_id = user_id_to_check if user_id_to_check is not None else state.user_id
    if target_user_id is None:
        return {"ok": False, "error": "查询自己的收藏时，需要先认证以获取用户ID。"}

    if ctx:
        await ctx.info(f"获取用户 {target_user_id} 的收藏")

    return await _api_tool_handler(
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


@mcp.tool(name="get_user_following", annotations=READ_ONLY_TOOL)
@ensure_json_serializable
@require_authentication
async def get_user_following(
    user_id_to_check: Optional[int] = Field(
        default=None, description="要查询的用户ID，不填则查询自己"
    ),
    restrict: RestrictMode = Field(default="public", description="可见性: public 或 private"),
    offset: int = Field(default=0, ge=0, description="分页偏移量"),
    view: ViewMode = Field(default="cards", description="输出格式"),
    limit: int = Field(default=settings.default_limit, ge=1, le=100, description="返回数量"),
    ctx: Context[ServerSession, object] = None,
) -> dict:
    """Retrieves a user's following list (Authentication required)."""
    target_user_id = user_id_to_check if user_id_to_check is not None else state.user_id
    if target_user_id is None:
        return {"ok": False, "error": "查询自己的关注列表时，需要先认证以获取用户ID。"}

    if ctx:
        await ctx.info(f"获取用户 {target_user_id} 的关注列表")

    return await _api_tool_handler(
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
