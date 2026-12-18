"""Run in your WSL shell to copy connection settings and embed its environment token."""
import json
import os
from pathlib import Path
import re
root = Path(__file__).resolve().parent
full = root.parent / 'LumaESP32'
source = (full / 'connection.h' if (full / 'connection.h').exists() else full / 'LumaESP32.ino').read_text()
token = os.environ.get('RYZE_DEVICE_TOKEN', '')
if len(token) < 16:
    raise SystemExit('Export RYZE_DEVICE_TOKEN (at least 16 characters) in this shell first.')
settings = []
for name in ('WIFI_SSID', 'WIFI_PASSWORD', 'HOST_ADDRESS', 'HOST_PORT'):
    match = re.search(r'^static const .*\b' + name + r'\s*=.*;', source, re.M)
    if not match:
        raise SystemExit('Missing firmware setting: ' + name)
    settings.append(match.group())
settings.append('static const char *DEVICE_TOKEN = ' + json.dumps(token) + ';')
path = root / 'connection.h'
path.touch(mode=0o600, exist_ok=True)
path.chmod(0o600)
path.write_text('\n'.join(settings) + '\n')
print('connection.h generated. Token hidden. Open LumaStatusDiagnostic.ino in Arduino IDE.')
