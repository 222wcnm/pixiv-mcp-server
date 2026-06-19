import base64
import json
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse


class InvalidCursor(ValueError):
    """Raised when a pagination cursor cannot be decoded."""


def parse_next_url_params(next_url: str | None) -> Dict[str, Any] | None:
    """Parse Pixiv next_url query parameters into the shape pixivpy accepts."""
    if not next_url:
        return None

    parsed = urlparse(next_url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    return {key: values[-1] if len(values) == 1 else values for key, values in params.items()}


def encode_cursor(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> Dict[str, Any]:
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode((cursor + padding).encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise InvalidCursor("cursor 格式无效") from exc

    if not isinstance(payload, dict):
        raise InvalidCursor("cursor 内容无效")
    return payload
