"""Reusable Pydantic models for consumers that validate common tool responses."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class V3ToolResponse(BaseModel):
    """Uniform v3 tool response envelope."""

    ok: bool = Field(description="操作是否成功")
    data: Optional[Any] = Field(default=None, description="结构化主数据")
    error: Optional[str] = Field(default=None, description="错误信息")
    meta: Dict[str, Any] = Field(default_factory=dict, description="分页、计数等元数据")
    display_markdown: Optional[str] = Field(default=None, description="仅用于客户端展示的 Markdown")


def tool_ok(
    data: Any = None,
    *,
    meta: Optional[Dict[str, Any]] = None,
    display_markdown: Optional[str] = None,
) -> Dict[str, Any]:
    response: Dict[str, Any] = {
        "ok": True,
        "data": {} if data is None else data,
        "error": None,
        "meta": meta or {},
    }
    if display_markdown is not None:
        response["display_markdown"] = display_markdown
    return response


def tool_error(error: str, *, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"ok": False, "data": None, "error": error, "meta": meta or {}}


# ========================= Card Models =========================


class IllustCard(BaseModel):
    """插画卡片信息"""

    id: int = Field(description="作品ID")
    title: str = Field(description="作品标题")
    author: str = Field(description="作者名称")
    author_id: int = Field(description="作者ID")
    preview_url: Optional[str] = Field(default=None, description="预览图URL")
    is_nsfw: bool = Field(default=False, description="是否为R-18内容")
    page_count: int = Field(default=1, description="图片数量")
    bookmark_count: int = Field(default=0, description="收藏数")
    tags: List[str] = Field(default_factory=list, description="标签列表")


class UserCard(BaseModel):
    """用户卡片信息"""

    id: int = Field(description="用户ID")
    name: str = Field(description="用户名")
    account: str = Field(description="账号名")
    profile_image_url: Optional[str] = Field(default=None, description="头像URL")
    illust_count: int = Field(default=0, description="作品数量")


class TrendTag(BaseModel):
    """热门标签"""

    tag: str = Field(description="标签名")
    translated_name: Optional[str] = Field(default=None, description="翻译名称")


# ========================= Response Models =========================


class ToolResponse(BaseModel):
    """统一工具响应基类"""

    ok: bool = Field(description="操作是否成功")
    message: Optional[str] = Field(default=None, description="提示信息")
    error: Optional[str] = Field(default=None, description="错误信息")


class IllustSearchResult(ToolResponse):
    """插画搜索结果"""

    cards: List[IllustCard] = Field(default_factory=list, description="插画卡片列表")
    markdown: Optional[str] = Field(default=None, description="Markdown格式输出")
    card_count: int = Field(default=0, description="返回的卡片总数")
    display_count: int = Field(default=0, description="实际显示的数量")
    nsfw_filtered: bool = Field(default=True, description="是否过滤了NSFW内容")


class UserSearchResult(ToolResponse):
    """用户搜索结果"""

    cards: List[UserCard] = Field(default_factory=list, description="用户卡片列表")
    markdown: Optional[str] = Field(default=None, description="Markdown格式输出")
    card_count: int = Field(default=0, description="返回的卡片总数")


class IllustDetailResult(ToolResponse):
    """插画详情结果"""

    illust: Optional[IllustCard] = Field(default=None, description="插画详情")
    markdown: Optional[str] = Field(default=None, description="Markdown格式输出")
    raw_data: Optional[Dict[str, Any]] = Field(default=None, description="原始API数据")


class TrendTagsResult(ToolResponse):
    """热门标签结果"""

    tags: List[TrendTag] = Field(default_factory=list, description="热门标签列表")
    summary: Optional[str] = Field(default=None, description="标签摘要")


# ========================= Download Models =========================


class DownloadTask(BaseModel):
    """下载任务状态"""

    task_id: str = Field(description="任务ID")
    illust_id: int = Field(description="作品ID")
    status: str = Field(
        description="任务状态: queued/downloading/processing/completed/failed/cancelled"
    )
    message: str = Field(description="状态消息")
    file_path: Optional[str] = Field(default=None, description="下载文件路径")


class DownloadResponse(ToolResponse):
    """下载响应"""

    task_ids: List[str] = Field(default_factory=list, description="创建的任务ID列表")


class DownloadTasksStatus(ToolResponse):
    """下载任务状态查询结果"""

    tasks: Dict[str, DownloadTask] = Field(default_factory=dict, description="任务状态字典")


# ========================= Config Models =========================


class ConfigUpdateResult(ToolResponse):
    """配置更新结果"""

    key: str = Field(description="配置项名称")
    new_value: Any = Field(description="新的配置值")
