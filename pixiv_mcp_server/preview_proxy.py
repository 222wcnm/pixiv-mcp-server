import asyncio
import logging
from urllib.parse import urlparse

from aiohttp import ClientSession, ClientTimeout, web

logger = logging.getLogger("pixiv-mcp-server")


MAX_RESPONSE_BYTES = 20 * 1024 * 1024
ALLOWED_IMAGE_DOMAINS = ("pximg.net", "pixiv.net")


def _is_allowed_upstream_url(url: str) -> bool:
    """Return whether a URL is a direct HTTPS request to an approved Pixiv image host."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return False

    if parsed.scheme != "https" or parsed.username or parsed.password:
        return False
    if port not in (None, 443):
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in ALLOWED_IMAGE_DOMAINS)


async def _handle_pximg(request: web.Request, proxy: str | None) -> web.StreamResponse:
    url = request.query.get("url", "").strip()
    if not url:
        return web.json_response({"ok": False, "error": "missing url"}, status=400)

    try:
        if urlparse(url).scheme != "https":
            return web.json_response(
                {"ok": False, "error": "only https urls are allowed"}, status=400
            )
    except ValueError:
        return web.json_response({"ok": False, "error": "invalid url"}, status=400)

    if not _is_allowed_upstream_url(url):
        return web.json_response({"ok": False, "error": "host not allowed"}, status=403)

    headers = {
        "Referer": "https://www.pixiv.net/",
        "User-Agent": "Mozilla/5.0 (PixivPreviewProxy)",
    }
    timeout = ClientTimeout(total=30)

    async with ClientSession(timeout=timeout) as session:
        try:
            async with session.get(
                url, headers=headers, proxy=proxy, allow_redirects=False
            ) as resp:
                content_length = resp.headers.get("Content-Length")
                if content_length and int(content_length) > MAX_RESPONSE_BYTES:
                    return web.json_response(
                        {"ok": False, "error": "response too large"}, status=413
                    )

                body = bytearray()
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        return web.json_response(
                            {"ok": False, "error": "response too large"}, status=413
                        )

                ctype = resp.headers.get("Content-Type", "application/octet-stream")
                response = web.Response(
                    body=bytes(body), headers={"Content-Type": ctype}, status=resp.status
                )
                response.headers["Cache-Control"] = "public, max-age=3600"
                return response
        except Exception as e:
            logger.warning(f"Fetch failed: {e}")
            return web.json_response({"ok": False, "error": str(e)}, status=502)


def start_preview_proxy(host: str, port: int, proxy: str | None) -> None:
    def _run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def handler_wrapper(request):
            return await _handle_pximg(request, proxy)

        app = web.Application()
        app.add_routes([web.get("/pximg", handler_wrapper)])
        runner = web.AppRunner(app)
        loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, host=host, port=port)
        loop.run_until_complete(site.start())
        logger.info(f"预览代理已监听 http://{host}:{port}/pximg?url=...")
        try:
            loop.run_forever()
        finally:
            loop.run_until_complete(runner.cleanup())
            loop.close()

    import threading

    th = threading.Thread(target=_run, name="pximg-proxy", daemon=True)
    th.start()
