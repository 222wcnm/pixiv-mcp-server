import asyncio
import logging
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Any, Dict, Optional
from urllib.parse import urlparse
from uuid import uuid4

from pixivpy3 import AppPixivAPI

from .config import Settings, settings
from .download_service import DownloadService

if TYPE_CHECKING:
    from .api_client import PixivAPIClient

logger = logging.getLogger("pixiv-mcp-server")

PAGINATION_CACHE_TTL_SECONDS = 15 * 60
PAGINATION_CACHE_MAX_ENTRIES = 32


@dataclass
class PaginationCacheEntry:
    items: list[Any]
    cursor_payload: Dict[str, Any]
    created_at: float

    def is_expired(self, now: float) -> bool:
        return now - self.created_at > PAGINATION_CACHE_TTL_SECONDS


def _build_api_options(app_settings: Settings) -> dict[str, Any]:
    if not app_settings.https_proxy:
        return {}
    return {
        "proxies": {
            "http": app_settings.https_proxy,
            "https": app_settings.https_proxy,
        }
    }


def mask_proxy_url(proxy: str) -> str:
    """Return a log-safe proxy URL without credentials."""
    try:
        parsed = urlparse(proxy)
        masked = f"{parsed.scheme}://{parsed.hostname}"
        if parsed.port:
            masked += f":{parsed.port}"
        return masked
    except Exception:
        return "<masked>"


class PixivState:
    """一个用于封装所有服务器状态的类。"""

    def __init__(self, app_settings: Settings = settings):
        self.settings = app_settings
        api_options = _build_api_options(app_settings)
        self.api = AppPixivAPI(**api_options)
        self.api_client: Optional[PixivAPIClient] = None
        self.is_authenticated = False
        self.user_id: Optional[int] = None
        self.refresh_token: Optional[str] = app_settings.pixiv_refresh_token
        self.download_path = app_settings.download_path
        self.filename_template = app_settings.filename_template

        # 预览直链代理配置
        self.preview_proxy_enabled = app_settings.preview_proxy_enabled
        self.preview_proxy_host = app_settings.preview_proxy_host
        self.preview_proxy_port = app_settings.preview_proxy_port

        # 下载任务状态跟踪
        self.download_tasks: Dict[str, Dict[str, Any]] = {}
        self.background_tasks: Dict[str, asyncio.Task[None]] = {}
        self.download_service = DownloadService(
            self.download_tasks, self.background_tasks, app_state=self
        )
        self.pagination_cache: OrderedDict[str, PaginationCacheEntry] = OrderedDict()

        # 动图输出格式 (gif, webp)
        self.ugoira_format = app_settings.ugoira_format

        # 并发控制器
        self.download_semaphore = asyncio.Semaphore(app_settings.download_semaphore)  # 网络I/O并发
        self.cpu_bound_semaphore = asyncio.Semaphore(
            app_settings.cpu_bound_semaphore
        )  # CPU密集型任务并发
        self.auth_lock = asyncio.Lock()  # 认证锁

        # 代理由 PixivPy3 作为 Requests 参数读取
        if app_settings.https_proxy:
            logger.info(f"已配置代理: {mask_proxy_url(app_settings.https_proxy)}")

    def _prune_pagination_cache(self) -> None:
        now = monotonic()
        expired_keys = [
            cache_id
            for cache_id, entry in self.pagination_cache.items()
            if entry.is_expired(now)
        ]
        for cache_id in expired_keys:
            self.pagination_cache.pop(cache_id, None)

        while len(self.pagination_cache) > PAGINATION_CACHE_MAX_ENTRIES:
            self.pagination_cache.popitem(last=False)

    def create_pagination_cache(
        self, items: list[Any], cursor_payload: Dict[str, Any]
    ) -> str:
        self._prune_pagination_cache()
        cache_id = uuid4().hex
        self.pagination_cache[cache_id] = PaginationCacheEntry(
            items=list(items),
            cursor_payload=cursor_payload,
            created_at=monotonic(),
        )
        self._prune_pagination_cache()
        return cache_id

    def get_pagination_cache(self, cache_id: str) -> PaginationCacheEntry | None:
        self._prune_pagination_cache()
        entry = self.pagination_cache.get(cache_id)
        if entry:
            self.pagination_cache.move_to_end(cache_id)
        return entry

    def drop_pagination_cache(self, cache_id: str) -> None:
        self.pagination_cache.pop(cache_id, None)


# 创建全局唯一的 state 实例
state = PixivState()
