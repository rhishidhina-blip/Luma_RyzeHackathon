"""Standalone audio bring-up server for the existing Luma ESP32 firmware."""
import argparse
import hmac
import io
import json
import math
import os
import re
from threading import Lock
import struct
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--seat', choices=['A', 'B', 'both'], default='A')
    parser.add_argument('--tone-seconds', type=int, default=3, help='Generated tone duration, 1–30 seconds')
    parser.add_argument('--wav', help='Optional mono PCM16 16000 Hz WAV; otherwise quiet test tones')
    parser.add_argument('--mode', choices=['headphones', 'speaker'], default='headphones')
    parser.add_argument('--headphones-disconnected', action='store_true', help='Confirm headphones unplugged for speaker mode')
    parser.add_argument('--speaker-isolated', action='store_true',
                        help='Confirm the group speaker is physically disconnected/isolated')
    args = parser.parse_args()
    if args.mode == 'headphones' and not args.speaker_isolated:
        parser.error('Headphone testing requires --speaker-isolated after physical confirmation')
    if args.mode == 'speaker' and (args.seat != 'A' or not args.headphones_disconnected):
        parser.error('Speaker testing requires --seat A --headphones-disconnected')
    if not 1 <= args.tone_seconds <= 30:
        parser.error('Tone duration must be 1–30 seconds')
    token = os.environ.get('RYZE_DEVICE_TOKEN', '')
    if len(token) < 16:
        parser.error('Set RYZE_DEVICE_TOKEN to the firmware token (at least 16 characters)')
    clips = {}
    for seat, hz in [('A', 440), ('B', 660)]:
        if args.wav:
            with wave.open(args.wav, 'rb') as audio:
                if audio.getparams()[:3] != (1, 2, 16000) or audio.getcomptype() != 'NONE':
                    parser.error('WAV must be uncompressed mono PCM16 at 16000 Hz')
                if audio.getnframes() > 16000 * 30:
                    parser.error('Limit test WAV to 30 seconds')
                pcm = audio.readframes(audio.getnframes())
        else:
            pcm = b''.join(struct.pack('<h', int(2500 * math.sin(2 * math.pi * hz * i / 16000)))
                           for i in range(16000 * args.tone_seconds))
        output = io.BytesIO()
        with wave.open(output, 'wb') as audio:
            audio.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            audio.writeframes(pcm)
        clips[seat] = output.getvalue()
    lock = Lock()
    controls_seen = {s: set() for s in clips}
    sessions = {s: uuid4().hex for s in clips}
    pending = {s: uuid4().hex if args.seat in (s, 'both') else '' for s in clips}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def respond(self, status, body=b'', headers=None):
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            if not hmac.compare_digest(self.headers.get('X-Luma-Token', ''), token):
                self.respond(403)
                return False
            return True

        def do_GET(self):
            if not self.authorized():
                return
            path = urlparse(self.path)
            seat = path.path.rsplit('/', 1)[-1]
            if seat not in clips:
                return self.respond(404)
            if path.path == '/device/status/' + seat:
                return self.respond(200, json.dumps({'session_id': sessions[seat],
                    'playback_token': pending[seat], 'audio_mode': args.mode, 'seat': seat, 'locale': 'diagnostic'}, separators=(',', ':')).encode(), {'Content-Type': 'application/json'})
            if path.path == '/device/play/' + seat:
                if parse_qs(path.query).get('session_id') != [sessions[seat]]:
                    return self.respond(409)
                with lock:
                    packet_token = pending[seat]
                if not packet_token:
                    return self.respond(204)
                print('Serving WAV to seat', seat, flush=True)
                return self.respond(200, clips[seat], {'Content-Type': 'audio/wav',
                    'X-Luma-Session': sessions[seat], 'X-Luma-Playback-Token': packet_token,
                    'X-Luma-Speaker-Isolated': '1' if args.mode == 'headphones' else '0',
                    'X-Luma-Audio-Mode': args.mode, 'X-Luma-Seat': seat, 'X-Luma-Language': 'diagnostic'})
            self.respond(404)

        def do_POST(self):
            if not self.authorized():
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4096:
                    return self.respond(400)
                body = json.loads(self.rfile.read(length))
                if self.path == '/device/control':
                    seat = body.get('seat')
                    event = body.get('event_id', '')
                    action = body.get('action')
                    if (seat not in clips or body.get('session_id') != sessions[seat]
                            or args.seat not in (seat, 'both') or action not in ('replay', 'next')
                            or not isinstance(event, str) or not re.fullmatch('[a-f0-9]{32}', event)):
                        return self.respond(409)
                    with lock:
                        if event not in controls_seen[seat]:
                            # Session-bound transport tokens ensure stale completion cannot
                            # acknowledge a replay. Only the requested seat is changed.
                            pending[seat] = uuid4().hex if action == 'replay' else ''
                            controls_seen[seat].add(event)
                            if len(controls_seen[seat]) > 128:
                                controls_seen[seat] = {event}
                    print('Control', action, 'accepted for seat', seat, flush=True)
                    return self.respond(202, b'{"accepted":true}')
                seat = self.path.rsplit('/', 1)[-1]
                if (self.path != '/device/complete/' + seat or seat not in clips):
                    return self.respond(404)
                with lock:
                    if (body.get('session_id') != sessions[seat] or not pending[seat]
                            or body.get('playback_token') != pending[seat]):
                        return self.respond(409)
                    pending[seat] = ''
                print('Playback acknowledged by seat', seat, '(listening still requires human confirmation)', flush=True)
                self.respond(200, b'{}')
            except (ValueError, TypeError, AttributeError):
                self.respond(400)

    print(f'Listening on port {args.port}; selected seat: {args.seat}. Ctrl+C to stop.', flush=True)
    ThreadingHTTPServer(('0.0.0.0', args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
