import asyncio
import base64
import json

import pytest

from pixiv_mcp_server import tools
from pixiv_mcp_server.config import Settings
from pixiv_mcp_server.pagination import decode_cursor, encode_cursor
from pixiv_mcp_server.state import PAGINATION_CACHE_TTL_SECONDS, PixivState, state


def _illust(illust_id: int, *, nsfw: bool = False) -> dict:
    return {
        "id": illust_id,
        "title": f"Illust {illust_id}",
        "x_restrict": 1 if nsfw else 0,
        "tags": [{"name": "R-18"}] if nsfw else [],
        "user": {"id": 1, "name": "Artist", "account": "artist"},
    }


class FakeAPIClient:
    def __init__(self):
        self.calls = []

    async def search_illust(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if len(self.calls) == 1:
            return {
                "illusts": [_illust(1), _illust(2, nsfw=True)],
                "next_url": (
                    "https://app-api.pixiv.net/v1/search/illust?word=cat&filter=for_ios&offset=30"
                ),
            }
        return {"illusts": [_illust(3)], "next_url": None}


class SequenceAPIClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def search_illust(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.responses[len(self.calls) - 1]


def _registry_with_client(client, *, default_limit: int = 10):
    injected_settings = Settings(_env_file=None, default_limit=default_limit, preview_proxy_enabled=False)
    injected_state = PixivState(injected_settings)
    injected_state.api_client = client
    server = tools.create_server(injected_settings, injected_state)
    return server.pixiv_registry, injected_state


def _old_uncompressed_cursor(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.mark.asyncio
async def test_all_tools_publish_output_schema():
    registered_tools = await tools.mcp.list_tools()

    assert registered_tools
    assert all(
        tool.outputSchema and tool.outputSchema["type"] == "object" for tool in registered_tools
    )


@pytest.mark.asyncio
async def test_create_server_uses_injected_settings_and_state():
    injected_settings = Settings(_env_file=None, default_limit=1, preview_proxy_enabled=False)
    injected_state = PixivState(injected_settings)
    injected_state.api_client = FakeAPIClient()

    server = tools.create_server(injected_settings, injected_state)
    registry = server.pixiv_registry
    result = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=None,
        search_r18=True,
    )

    assert registry.settings is injected_settings
    assert registry.state is injected_state
    assert result["meta"]["display_count"] == 1


@pytest.mark.asyncio
async def test_api_handler_filters_nsfw_and_uses_pixiv_next_params(monkeypatch):
    fake_client = FakeAPIClient()
    monkeypatch.setattr(state, "api_client", fake_client)

    first_page = await tools._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        offset=0,
        limit=10,
        search_r18=False,
    )

    assert [card["id"] for card in first_page["data"]["cards"]] == [1]
    assert first_page["meta"]["filtered_count"] == 1
    assert first_page["meta"]["pagination"]["next_offset"] == "30"
    assert first_page["meta"]["pagination"]["cursor"]

    second_page = await tools.next_page(first_page["meta"]["pagination"]["cursor"])

    assert [card["id"] for card in second_page["data"]["cards"]] == [3]
    assert fake_client.calls[1] == (
        (),
        {"word": "cat", "filter": "for_ios", "offset": "30"},
    )


@pytest.mark.asyncio
async def test_api_handler_truncates_structured_cards_and_markdown():
    fake_client = SequenceAPIClient(
        [{"illusts": [_illust(i) for i in range(1, 13)], "next_url": None}]
    )
    registry, _ = _registry_with_client(fake_client)

    result = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=5,
        search_r18=True,
    )

    assert [card["id"] for card in result["data"]["cards"]] == [1, 2, 3, 4, 5]
    assert result["display_markdown"].count("**ID ") == 5
    assert result["meta"]["display_count"] == 5
    assert result["meta"]["pagination"]["remaining_cached_count"] == 7


@pytest.mark.asyncio
async def test_api_handler_uses_title_without_passing_it_to_pixiv():
    fake_client = SequenceAPIClient([{"illusts": [_illust(1)], "next_url": None}])
    registry, _ = _registry_with_client(fake_client)

    result = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=5,
        search_r18=True,
        title="自定义标题",
    )

    assert "title" not in fake_client.calls[0][1]
    assert "自定义标题" in result["display_markdown"]


@pytest.mark.asyncio
async def test_next_page_consumes_cached_results_without_pixiv_call():
    fake_client = SequenceAPIClient(
        [{"illusts": [_illust(i) for i in range(1, 13)], "next_url": None}]
    )
    registry, _ = _registry_with_client(fake_client)

    first_page = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=5,
        search_r18=True,
    )
    second_page = await registry.next_page(first_page["meta"]["pagination"]["cursor"])
    retried_second_page = await registry.next_page(first_page["meta"]["pagination"]["cursor"])
    third_page = await registry.next_page(second_page["meta"]["pagination"]["cursor"])

    assert [card["id"] for card in first_page["data"]["cards"]] == [1, 2, 3, 4, 5]
    assert [card["id"] for card in second_page["data"]["cards"]] == [6, 7, 8, 9, 10]
    assert [card["id"] for card in retried_second_page["data"]["cards"]] == [6, 7, 8, 9, 10]
    assert [card["id"] for card in third_page["data"]["cards"]] == [11, 12]
    assert third_page["meta"]["pagination"]["has_more"] is False
    assert len(fake_client.calls) == 1


@pytest.mark.asyncio
async def test_next_page_calls_pixiv_after_cache_is_exhausted():
    fake_client = SequenceAPIClient(
        [
            {
                "illusts": [_illust(i) for i in range(1, 13)],
                "next_url": "https://app-api.pixiv.net/v1/search/illust?word=cat&offset=30",
            },
            {"illusts": [_illust(101), _illust(102)], "next_url": None},
        ]
    )
    registry, _ = _registry_with_client(fake_client)

    first_page = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=5,
        search_r18=True,
    )
    second_page = await registry.next_page(first_page["meta"]["pagination"]["cursor"])
    third_page = await registry.next_page(second_page["meta"]["pagination"]["cursor"])
    fourth_page = await registry.next_page(third_page["meta"]["pagination"]["cursor"])

    assert [card["id"] for card in third_page["data"]["cards"]] == [11, 12]
    assert third_page["meta"]["pagination"]["remaining_cached_count"] == 0
    assert [card["id"] for card in fourth_page["data"]["cards"]] == [101, 102]
    assert fake_client.calls[1] == ((), {"word": "cat", "offset": "30"})


@pytest.mark.asyncio
async def test_raw_view_truncates_and_continues_from_cache():
    fake_client = SequenceAPIClient(
        [{"illusts": [_illust(i) for i in range(1, 8)], "next_url": None}]
    )
    registry, _ = _registry_with_client(fake_client)

    first_page = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        view="raw",
        limit=3,
        search_r18=True,
    )
    second_page = await registry.next_page(first_page["meta"]["pagination"]["cursor"])

    assert [illust["id"] for illust in first_page["data"]["illusts"]] == [1, 2, 3]
    assert len(first_page["data"]["summary"]) == 3
    assert [illust["id"] for illust in second_page["data"]["illusts"]] == [4, 5, 6]
    assert len(fake_client.calls) == 1


@pytest.mark.asyncio
async def test_pagination_hides_next_url_and_cursor_decode_remains_compatible():
    fake_client = SequenceAPIClient(
        [
            {
                "illusts": [_illust(i) for i in range(1, 8)],
                "next_url": "https://app-api.pixiv.net/v1/search/illust?word=cat&offset=30",
            }
        ]
    )
    registry, _ = _registry_with_client(fake_client)

    result = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=5,
        search_r18=True,
    )
    pagination = result["meta"]["pagination"]

    assert "next_url" not in pagination
    assert pagination["cursor"].startswith("z:")
    assert decode_cursor(pagination["cursor"])["cache_id"]

    old_cursor = _old_uncompressed_cursor(
        {
            "api_method_name": "search_illust",
            "args": ["cat"],
            "next_params": {"offset": "30"},
            "response_key": "illusts",
            "view": "cards",
            "limit": 5,
            "show_nsfw": True,
            "error_message": "search failed",
            "not_found_message": "not found",
        }
    )
    assert decode_cursor(old_cursor)["next_params"] == {"offset": "30"}


@pytest.mark.asyncio
async def test_expired_cache_cursor_returns_clear_error():
    fake_client = SequenceAPIClient(
        [{"illusts": [_illust(i) for i in range(1, 8)], "next_url": None}]
    )
    registry, injected_state = _registry_with_client(fake_client)

    result = await registry._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=5,
        search_r18=True,
    )
    cache_id = decode_cursor(result["meta"]["pagination"]["cursor"])["cache_id"]
    injected_state.pagination_cache[cache_id].created_at -= PAGINATION_CACHE_TTL_SECONDS + 1

    next_page = await registry.next_page(result["meta"]["pagination"]["cursor"])

    assert next_page["ok"] is False
    assert "分页缓存已过期" in next_page["error"]
    assert len(fake_client.calls) == 1


@pytest.mark.asyncio
async def test_next_page_rejects_invalid_cursor():
    result = await tools.next_page("not-a-valid-cursor")

    assert result["ok"] is False
    assert result["data"] is None
    assert "cursor" in result["error"]


@pytest.mark.asyncio
async def test_next_page_rejects_incomplete_cursor():
    result = await tools.next_page(encode_cursor({}))

    assert result["ok"] is False
    assert "cursor" in result["error"]


@pytest.mark.parametrize("cache_offset", [1.5, "1", True])
@pytest.mark.asyncio
async def test_next_page_rejects_non_integer_cache_offset(cache_offset):
    result = await tools.next_page(encode_cursor({"cache_id": "abc", "cache_offset": cache_offset}))

    assert result["ok"] is False
    assert "cache_offset 必须是整数" in result["error"]


@pytest.mark.asyncio
async def test_next_page_rejects_negative_cache_offset():
    result = await tools.next_page(encode_cursor({"cache_id": "abc", "cache_offset": -1}))

    assert result["ok"] is False
    assert "cache_offset 不能为负数" in result["error"]


@pytest.mark.asyncio
async def test_manage_download_tasks_cancels_background_task(monkeypatch):
    task_id = "task_test"
    background_task = asyncio.create_task(asyncio.Event().wait())
    monkeypatch.setitem(
        state.download_tasks,
        task_id,
        {"status": "processing", "message": "working", "updated_at": 0},
    )
    monkeypatch.setitem(state.background_tasks, task_id, background_task)

    result = await tools.manage_download_tasks(
        task_id=task_id,
        task_ids=None,
        action="cancel",
        ctx=None,
    )
    await asyncio.sleep(0)

    assert result["data"]["results"][task_id]["status"] == "cancelled"
    assert state.download_tasks[task_id]["status"] == "cancelled"
    assert background_task.cancelled()


@pytest.mark.asyncio
async def test_update_setting_changes_runtime_default_limit(monkeypatch):
    fake_client = FakeAPIClient()
    monkeypatch.setattr(state, "api_client", fake_client)
    monkeypatch.setattr(tools.settings, "default_limit", 10)
    monkeypatch.setattr(state, "default_limit", 10, raising=False)

    result = await tools.update_setting(key="default_limit", value=1, ctx=None)
    search_result = await tools._api_tool_handler(
        "search_illust",
        "cat",
        response_key="illusts",
        limit=None,
        search_r18=True,
    )

    assert result["ok"] is True
    assert tools.settings.default_limit == 1
    assert search_result["meta"]["display_count"] == 1


@pytest.mark.asyncio
async def test_update_setting_rejects_invalid_filename_template():
    result = await tools.update_setting(
        key="filename_template",
        value="{unknown}",
        ctx=None,
    )

    assert result["ok"] is False
    assert "文件名模板无效" in result["error"]
