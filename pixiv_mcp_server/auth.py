import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger("pixiv-mcp-server")


@dataclass(frozen=True)
class AuthResult:
    is_authenticated: bool
    user_id: Optional[int]


class AuthService:
    def __init__(self, api, refresh_token: Optional[str]) -> None:
        self.api = api
        self.refresh_token = refresh_token

    def authenticate(self) -> AuthResult:
        if not self.refresh_token:
            logger.info("未在环境中找到 refresh_token，将以匿名模式运行。")
            return AuthResult(False, None)

        logger.info("检测到 refresh_token，正在尝试自动认证...")
        try:
            self.api.auth(refresh_token=self.refresh_token)
            user_id = self.api.user_id
            logger.info(f"自动认证成功！用户ID: {user_id}")
            return AuthResult(True, user_id)
        except Exception as exc:
            logger.warning(f"自动认证失败: {exc}")
            logger.warning("将以匿名模式运行。请检查 REFRESH_TOKEN 是否有效或网络/代理设置。")
            return AuthResult(False, None)

    async def authenticate_async(self) -> AuthResult:
        return await asyncio.to_thread(self.authenticate)
