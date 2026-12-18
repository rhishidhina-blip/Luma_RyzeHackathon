"""Check a running Luma server without logging authentication secrets."""
import argparse
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != 'http' or not url.hostname or url.username or url.password or url.query or url.fragment:
        parser.error('Use an HTTP server URL without credentials or query parameters.')
    token = os.environ.get('RYZE_DEVICE_TOKEN', '')
    if len(token) < 16:
        parser.error('Export your RYZE_DEVICE_TOKEN first.')
    results = {}
    for name, supplied, expected in [('valid_token', token, {200}),
                                     ('incorrect_token', token + '-invalid', {401, 403})]:
        request = Request(args.url.rstrip('/') + '/device/status/A', headers={'X-Luma-Token': supplied})
        try:
            with urlopen(request, timeout=5) as response:
                code = response.status
                payload = json.loads(response.read(65536))
                if name == 'valid_token':
                    results['status_fields_present'] = all(key in payload for key in ('session_id', 'playback_token', 'audio_mode'))
        except HTTPError as error:
            code = error.code
        except (URLError, OSError, ValueError):
            results[name] = {'passed': False, 'error': 'Server unreachable, timed out, or returned invalid JSON. Check server startup, address and port forwarding.'}
            continue
        results[name] = {'http_status': code, 'passed': code in expected}
    print(json.dumps(results, indent=2))
    return 0 if all(results.get(name, {}).get('passed') for name in ('valid_token', 'incorrect_token')) and results.get('status_fields_present') else 1


if __name__ == '__main__':
    raise SystemExit(main())
