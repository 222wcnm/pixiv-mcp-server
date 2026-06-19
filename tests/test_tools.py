import asyncio

import pytest

from pixiv_mcp_server import tools
from pixiv_mcp_server.config import Settings
from pixiv_mcp_server.pagination import encode_cursor
from pixiv_mcp_server.state import PixivState, state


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
