import asyncio

from aiohttp.test_utils import make_mocked_request

from pixiv_mcp_server.preview_proxy import _handle_pximg


def _json_body(response):
    return response.text


def test_preview_proxy_rejects_missing_url():
    request = make_mocked_request("GET", "/pximg")

    response = asyncio.run(_handle_pximg(request, proxy=None))

    assert response.status == 400
    assert "missing url" in _json_body(response)


def test_preview_proxy_rejects_non_https_url():
    request = make_mocked_request("GET", "/pximg?url=http://i.pximg.net/image.jpg")

    response = asyncio.run(_handle_pximg(request, proxy=None))

    assert response.status == 400
    assert "only https urls are allowed" in _json_body(response)


def test_preview_proxy_rejects_non_pixiv_host():
    request = make_mocked_request("GET", "/pximg?url=https://example.com/image.jpg")

    response = asyncio.run(_handle_pximg(request, proxy=None))

    assert response.status == 403
    assert "host not allowed" in _json_body(response)


def test_preview_proxy_rejects_lookalike_pixiv_host():
    request = make_mocked_request("GET", "/pximg?url=https://evilpximg.net/image.jpg")

    response = asyncio.run(_handle_pximg(request, proxy=None))

    assert response.status == 403
    assert "host not allowed" in _json_body(response)


def test_preview_proxy_rejects_nonstandard_port():
    request = make_mocked_request("GET", "/pximg?url=https://i.pximg.net:8443/image.jpg")

    response = asyncio.run(_handle_pximg(request, proxy=None))

    assert response.status == 403
    assert "host not allowed" in _json_body(response)


def test_preview_proxy_rejects_malformed_port():
    request = make_mocked_request("GET", "/pximg?url=https://i.pximg.net:invalid/image.jpg")

    response = asyncio.run(_handle_pximg(request, proxy=None))

    assert response.status == 403
    assert "host not allowed" in _json_body(response)
