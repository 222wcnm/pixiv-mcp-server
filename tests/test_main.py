import sys
from types import SimpleNamespace

import pytest

from pixiv_mcp_server import __main__ as main_module


@pytest.mark.parametrize(
    ("transport", "expected_transport"),
    [
        ("stdio", "stdio"),
        ("sse", "sse"),
        ("http", "streamable-http"),
    ],
)
def test_main_configures_fastmcp_transport_without_unsupported_kwargs(
    monkeypatch, transport, expected_transport
):
    calls = []
    fake_mcp = SimpleNamespace(
        settings=SimpleNamespace(host=None, port=None),
        run=lambda **kwargs: calls.append(kwargs),
    )

    monkeypatch.setattr(main_module, "_initialize_server", lambda app_settings, app_state: None)
    monkeypatch.setattr(main_module, "create_server", lambda app_settings, app_state: fake_mcp)
    monkeypatch.setattr(
        sys,
        "argv",
        ["pixiv-mcp-server", transport, "--host", "127.0.0.2", "--port", "9001"],
    )

    main_module.main()

    assert fake_mcp.settings.host == "127.0.0.2"
    assert fake_mcp.settings.port == 9001
    assert calls == [{"transport": expected_transport}]


def test_warn_missing_refresh_token_logs_recovery_commands(caplog):
    fake_state = SimpleNamespace(refresh_token="")

    main_module._warn_missing_refresh_token(fake_state)

    messages = "\n".join(record.message for record in caplog.records)
    assert "PIXIV_REFRESH_TOKEN" in messages
    assert "uvx gppt login -j" in messages
    assert "uv run python get_token.py --env-file .env" in messages
