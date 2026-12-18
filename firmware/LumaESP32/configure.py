"""Generate connection.h from local environment variables."""
import json
import os
from pathlib import Path


def required(name):
    value = os.environ.get(name, "")
    if not value:
        raise SystemExit(f"Set {name} before generating connection.h.")
    return value


ssid = required("LUMA_WIFI_SSID")
password = required("LUMA_WIFI_PASSWORD")
host = required("LUMA_HOST_ADDRESS")
token = required("RYZE_DEVICE_TOKEN")
if len(token) < 16 or not token.isascii() or not token.isprintable():
    raise SystemExit("RYZE_DEVICE_TOKEN must contain 16 or more printable ASCII characters.")
try:
    port = int(os.environ.get("RYZE_SERVER_PORT", "8765"))
    if not 1 <= port <= 65535:
        raise ValueError
except ValueError:
    raise SystemExit("RYZE_SERVER_PORT must be between 1 and 65535.") from None

lines = ["#pragma once"]
for name, value in (
    ("WIFI_SSID", ssid), ("WIFI_PASSWORD", password),
    ("HOST_ADDRESS", host), ("DEVICE_TOKEN", token),
):
    lines.append(f"static const char *{name} = {json.dumps(value, ensure_ascii=False)};")
lines.append(f"static const uint16_t HOST_PORT = {port};")

header = Path(__file__).resolve().with_name("connection.h")
header.touch(mode=0o600, exist_ok=True)
header.chmod(0o600)
header.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("Private connection.h generated.")
