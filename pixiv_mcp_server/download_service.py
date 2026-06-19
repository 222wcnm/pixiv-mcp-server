import asyncio
import time
import uuid
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Dict, Iterable, List

if TYPE_CHECKING:
    from .state import PixivState


@dataclass(frozen=True)
class DownloadOptions:
    webp_quality: int
    webp_preset: str
    webp_lossless: bool
    gif_preset: str
    gif_fps: int | None


class DownloadService:
    """Owns download task state and background asyncio tasks."""

    def __init__(
        self,
        task_store: Dict[str, Dict[str, Any]],
        background_tasks: Dict[str, asyncio.Task[None]],
        *,
        app_state: "PixivState",
    ) -> None:
        self.task_store = task_store
        self.background_tasks = background_tasks
        self.app_state = app_state

    def _remove_background_task(self, task_id: str, _task: asyncio.Future[None]) -> None:
        self.background_tasks.pop(task_id, None)

    def create_tasks(self, illust_ids: Iterable[int], options: DownloadOptions) -> List[str]:
        from .downloader import _background_download_single

        task_ids: List[str] = []
        for illust_id in illust_ids:
            task_id = f"task_{uuid.uuid4()}"
            task_ids.append(task_id)
            self.task_store[task_id] = {
                "illust_id": illust_id,
                "status": "queued",
                "message": "任务已创建，正在等待调度。",
                "updated_at": time.time(),
            }
            background_task = asyncio.create_task(
                _background_download_single(
                    app_state=self.app_state,
                    task_id=task_id,
                    illust_id=illust_id,
                    webp_quality=options.webp_quality,
                    webp_preset=options.webp_preset,
                    webp_lossless=options.webp_lossless,
                    gif_preset=options.gif_preset,
                    gif_fps=options.gif_fps,
                ),
                name=f"pixiv-download-{illust_id}",
            )
            self.background_tasks[task_id] = background_task
            background_task.add_done_callback(partial(self._remove_background_task, task_id))
        return task_ids

    def recent_tasks(self, limit: int = 10) -> Dict[str, Dict[str, Any]]:
        return dict(
            sorted(
                self.task_store.items(),
                key=lambda item: item[1].get("updated_at", 0),
                reverse=True,
            )[:limit]
        )

    def get_tasks(self, task_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        return {
            task_id: self.task_store.get(
                task_id, {"status": "not_found", "message": "未找到指定的任务ID。"}
            )
            for task_id in task_ids
        }

    def cancel_tasks(self, task_ids: Iterable[str]) -> Dict[str, Any]:
        cancelled_count = 0
        not_found_count = 0
        results: Dict[str, Dict[str, Any]] = {}

        for task_id in task_ids:
            task_info = self.task_store.get(task_id)
            if not task_info:
                not_found_count += 1
                results[task_id] = {"status": "not_found"}
                continue

            if task_info["status"] in ["queued", "pending", "downloading", "processing"]:
                background_task = self.background_tasks.get(task_id)
                if background_task and not background_task.done():
                    background_task.cancel()
                task_info["status"] = "cancelled"
                task_info["message"] = "任务已被用户取消。"
                task_info["updated_at"] = time.time()
                cancelled_count += 1
                results[task_id] = {"status": "cancelled"}
            else:
                results[task_id] = {
                    "status": task_info["status"],
                    "message": "任务已完成或失败，无法取消。",
                }

        return {
            "results": results,
            "cancelled_count": cancelled_count,
            "not_found_count": not_found_count,
        }
