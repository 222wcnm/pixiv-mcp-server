from pixiv_mcp_server import state as state_module


def test_pixiv_state_passes_proxy_to_api_constructor(monkeypatch):
    captured_options = {}

    class FakeAppPixivAPI:
        def __init__(self, **kwargs):
            captured_options.update(kwargs)

    proxy = "http://user:password@127.0.0.1:7890"
    monkeypatch.setattr(state_module, "AppPixivAPI", FakeAppPixivAPI)
    monkeypatch.setattr(state_module.settings, "https_proxy", proxy)

    state_module.PixivState()

    assert captured_options == {
        "proxies": {
            "http": proxy,
            "https": proxy,
        }
    }
