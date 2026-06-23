import importlib.util
from pathlib import Path

GET_TOKEN_PATH = Path(__file__).resolve().parents[1] / "get_token.py"
SPEC = importlib.util.spec_from_file_location("get_token", GET_TOKEN_PATH)
assert SPEC and SPEC.loader
get_token = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(get_token)


def test_create_or_update_env_file_creates_requested_path(tmp_path):
    env_path = tmp_path / "nested" / ".env"

    result = get_token.create_or_update_env_file("refresh-token", env_path)

    assert result is True
    assert "PIXIV_REFRESH_TOKEN=refresh-token" in env_path.read_text(encoding="utf-8")


def test_create_or_update_env_file_updates_only_refresh_token(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "DOWNLOAD_PATH=./old\nPIXIV_REFRESH_TOKEN=old-token\nDEFAULT_LIMIT=5\n",
        encoding="utf-8",
    )

    result = get_token.create_or_update_env_file("new-token", env_path)

    assert result is True
    assert env_path.read_text(encoding="utf-8").splitlines() == [
        "DOWNLOAD_PATH=./old",
        "PIXIV_REFRESH_TOKEN=new-token",
        "DEFAULT_LIMIT=5",
    ]


def test_get_existing_refresh_token_reads_requested_path(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("PIXIV_REFRESH_TOKEN=existing-token\n", encoding="utf-8")

    assert get_token.get_existing_refresh_token(env_path) == "existing-token"


def test_manual_fallback_prints_full_token_only_after_confirmation(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")

    get_token._offer_manual_token_fallback("secret-refresh-token", tmp_path / ".env", OSError("no"))

    output = capsys.readouterr().out
    assert "secret-refresh-token" in output
    assert "PIXIV_REFRESH_TOKEN=secret-refresh-token" in output


def test_manual_fallback_hides_full_token_without_confirmation(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")

    get_token._offer_manual_token_fallback("secret-refresh-token", tmp_path / ".env", OSError("no"))

    output = capsys.readouterr().out
    assert "secret-refresh-token" not in output
    assert "secret...-token" in output
