import pytest
from pydantic import ValidationError

from pixiv_mcp_server import config


def test_fix_key_value_format_updates_whitelisted_environment(monkeypatch):
    monkeypatch.delenv("PIXIV_REFRESH_TOKEN", raising=False)

    config._fix_key_value_format(
        {"PIXIV_REFRESH_TOKEN"},
        {"pixiv_refresh_token": "PIXIV_REFRESH_TOKEN=secret-token"},
    )

    assert config.os.environ["PIXIV_REFRESH_TOKEN"] == "secret-token"


def test_parse_multiline_env_only_extracts_whitelisted_keys(monkeypatch):
    monkeypatch.delenv("DOWNLOAD_PATH", raising=False)
    monkeypatch.delenv("UNRELATED_SECRET", raising=False)

    config._parse_multiline_env(
        {"DOWNLOAD_PATH"},
        {"MCP_ENV": "DOWNLOAD_PATH=D:/Pixiv\nUNRELATED_SECRET=do-not-copy"},
    )

    assert config.os.environ["DOWNLOAD_PATH"] == "D:/Pixiv"
    assert "UNRELATED_SECRET" not in config.os.environ


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("preview_proxy_port", 0),
        ("download_semaphore", 0),
        ("cpu_bound_semaphore", 0),
        ("default_limit", 101),
        ("ugoira_format", "mp4"),
    ],
)
def test_settings_reject_invalid_runtime_bounds(key, value):
    with pytest.raises(ValidationError):
        config.Settings(_env_file=None, **{key: value})
