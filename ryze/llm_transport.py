"""Send one bounded inference request to a resident llama.cpp process."""

from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import json
import math
from time import monotonic
from urllib.parse import urlsplit

from .contracts import ServiceError


_MAX_RESPONSE_BYTES = 1024 * 1024
_TIMING_FIELDS = ("cache_n", "prompt_n", "prompt_ms", "predicted_n", "predicted_ms")


def validate_server_url(url: str) -> tuple[str, int]:
    """Accept an HTTP origin on loopback, without proxy or DNS dependence."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if host == "localhost":
            host = "127.0.0.1"
        port = parts.port if parts.port is not None else 80
        if (parts.scheme == "http" and host and ip_address(host).is_loopback
                and parts.path in ("", "/") and not parts.query and not parts.fragment
                and parts.username is None and parts.password is None
                and not any(char.isspace() or char in "?#" for char in url)
                and 1 <= port <= 65535):
            return host, port
    except ValueError:
        pass
    raise ServiceError("unavailable: Qwen server URL must be a loopback HTTP origin")


def complete(url: str, prompt: str, *, schema: dict, tokens: int,
             timeout: float, cache_prompt: bool = True) -> tuple[bytes, bytes]:
    """Return generated text and optional JSON timing counters as UTF-8 bytes."""
    host, port = validate_server_url(url)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ServiceError("timeout")
    request = json.dumps({
        "prompt": prompt, "json_schema": schema, "n_predict": tokens,
        "temperature": 0, "stream": False, "cache_prompt": cache_prompt,
    }, ensure_ascii=False, allow_nan=False).encode()
    deadline = monotonic() + timeout
    conn = HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("POST", "/completion", request, {"Content-Type": "application/json"})
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        if conn.sock:
            conn.sock.settimeout(remaining)
        with conn.getresponse() as response:
            if response.status != 200:
                raise ServiceError(f"unavailable: Qwen server returned HTTP {response.status}")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
        if monotonic() >= deadline:
            raise TimeoutError
    except TimeoutError:
        raise ServiceError("timeout") from None
    except (OSError, HTTPException):
        raise ServiceError("unavailable: could not complete request to local Qwen server") from None
    finally:
        conn.close()

    if len(body) > _MAX_RESPONSE_BYTES:
        raise ServiceError("unavailable: Qwen server response exceeded its size limit")
    try:
        result = json.loads(body)
        content = result["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError
        output = content.encode()
    except (UnicodeError, ValueError, KeyError, TypeError, RecursionError):
        raise ServiceError("unavailable: Qwen server returned an invalid completion") from None

    timings = result.get("timings")
    counters = {}
    if isinstance(timings, dict):
        for field in _TIMING_FIELDS:
            value = timings.get(field)
            if type(value) in (int, float) and 0 <= value <= 1e12:
                counters[field] = value
    return output, json.dumps(counters).encode()
