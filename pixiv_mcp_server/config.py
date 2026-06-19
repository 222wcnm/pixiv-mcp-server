import os
from collections.abc import Mapping
from typing import Literal

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    pixiv_refresh_token: str = Field(default="", validate_default=False)
    download_path: str = "./downloads"
    filename_template: str = "{author} - {title}_{id}"
    ugoira_format: Literal["webp", "gif"] = "webp"
    preview_proxy_enabled: bool = True
    preview_proxy_host: str = "127.0.0.1"
    preview_proxy_port: int = Field(default=8643, ge=1, le=65535)
    download_semaphore: int = Field(default=8, ge=1)
    cpu_bound_semaphore: int = Field(default=2, ge=1)
    https_proxy: str = ""
    default_limit: int = Field(default=10, ge=1, le=100)


def _fix_key_value_format(whitelist_keys: set[str], env_snapshot: Mapping[str, str]) -> None:
    """Normalize clients that pass a value as ``KEY=VALUE``."""
    for key in whitelist_keys:
        for candidate_key in (key, key.lower()):
            raw_value = env_snapshot.get(candidate_key)
            if not isinstance(raw_value, str) or "=" not in raw_value:
                continue
            raw_key, value = raw_value.split("=", 1)
            if raw_key.strip().lower() == key.lower():
                os.environ[key] = value


def _parse_multiline_env(whitelist_keys: set[str], env_snapshot: Mapping[str, str]) -> None:
    """Extract approved settings from multiline environment payloads."""
    normalized_keys = {key.lower(): key for key in whitelist_keys}
    for value in env_snapshot.values():
        if not isinstance(value, str) or "\n" not in value:
            continue
        for line in value.splitlines():
            if "=" not in line:
                continue
            raw_key, raw_value = line.split("=", 1)
            matched_key = normalized_keys.get(raw_key.strip().lower())
            if matched_key:
                os.environ[matched_key] = raw_value


def _normalize_environment() -> None:
    load_dotenv()
    whitelist_keys = {key.upper() for key in Settings.model_fields}
    whitelist_keys.update({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})
    env_snapshot = dict(os.environ)
    _fix_key_value_format(whitelist_keys, env_snapshot)
    _parse_multiline_env(whitelist_keys, env_snapshot)


_normalize_environment()
settings = Settings()
