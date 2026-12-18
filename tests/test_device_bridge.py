from dataclasses import asdict
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from ryze.app import Laptop, _device_wav_16k, serve
from ryze.fixtures import FixturePorts, fixture_pack
from ryze.generation import PackStore


class DeviceBridgeTests(unittest.TestCase):
    TOKEN = "test-device-token-123456"

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        ports = FixturePorts()
        pack = PackStore(root)._render(fixture_pack(), ports, "device-bridge")
        (root / "published.json").write_text(json.dumps(asdict(pack)), encoding="utf-8")
        self.laptop = Laptop(root, ports, None, scripted=True, device_mode=True,
                             speaker_isolated=True)
        self.addCleanup(self.laptop.close)
        self.laptop.start("A", "en")
        self.laptop.start("B", "es")
        with patch("ryze.app.ThreadingHTTPServer") as factory:
            self.server = factory.return_value.__enter__.return_value
            self.server.server_port = 8765
            serve(self.laptop, 8765, device_token=self.TOKEN, speaker_isolated=True)
        self.handler = factory.call_args.args[1]

    def request(self, method, path, body=b"", headers=None):
        instance = object.__new__(self.handler)
        instance.server = self.server
        instance.path = path
        instance.headers = Message()
        instance.headers["X-Luma-Token"] = self.TOKEN
        instance.headers["Content-Length"] = str(len(body))
        for name, value in (headers or {}).items():
            if name in instance.headers:
                instance.headers.replace_header(name, value)
            else:
                instance.headers[name] = value
        instance.rfile = BytesIO(body)
        instance.wfile = BytesIO()
        statuses, response_headers = [], {}
        instance.send_response = statuses.append
        instance.send_header = response_headers.__setitem__
        instance.end_headers = lambda: None
        getattr(instance, f"do_{method.upper()}")()
        return statuses[0], response_headers, instance.wfile.getvalue()

    def test_status_authentication_accepts_valid_and_rejects_wrong_token(self):
        status, _, _ = self.request("GET", "/device/status/A")
        self.assertEqual(status, 200)
        status, _, _ = self.request("GET", "/device/status/A", headers={"X-Luma-Token": "incorrect-token"})
        self.assertEqual(status, 401)

    def test_current_headphone_isolation_can_be_confirmed_without_losing_restored_sessions(self):
        from urllib.parse import urlencode
        session = self.laptop.device_session("A")
        self.laptop.speaker_isolated = False
        self.server.speaker_isolated = False
        status, _, _ = self.request("POST", "/facilitator",
            urlencode({"action": "output headphones"}).encode(), {"Host": "127.0.0.1:8765"})
        self.assertEqual(status, 303)
        self.assertEqual(self.laptop.device_session("A"), session)
        self.assertEqual(self.request("GET", f"/device/play/A?session_id={session}")[0], 200)

    def test_output_selection_routes_speaker_and_blocks_second_seat(self):
        from urllib.parse import urlencode
        self.laptop.end("A")
        self.laptop.end("B")
        status, _, _ = self.request("POST", "/facilitator",
            urlencode({"action": "output speaker"}).encode(), {"Host": "127.0.0.1:8765"})
        self.assertEqual(status, 303)
        self.assertEqual(self.laptop.audio_mode, "speaker")
        self.laptop.start("A", "es")
        with self.assertRaisesRegex(ValueError, "seat A only"):
            self.laptop.start("B", "en")
        status, _, data = self.request("GET", "/device/status/A")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["audio_mode"], "speaker")
        self.assertIn(b'"audio_mode":"speaker"', data)
        session = self.laptop.device_session("A")
        status, headers, audio = self.request("GET", f"/device/play/A?session_id={session}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Luma-Audio-Mode"], "speaker")
        self.assertEqual(headers["X-Luma-Speaker-Isolated"], "0")
        self.assertTrue(audio.startswith(b"RIFF"))
        status, _, _ = self.request("POST", "/facilitator",
            urlencode({"action": "output headphones"}).encode(), {"Host": "127.0.0.1:8765"})
        self.assertEqual(status, 400)

    def speech_chunk(self, seat, session, capture, sequence, final, pcm, intent="answer"):
        return self.request("POST", f"/device/speech/{seat}", pcm, {
            "Content-Type": "application/octet-stream",
            "X-Luma-Session": session,
            "X-Luma-Capture": capture,
            "X-Luma-Sequence": str(sequence),
            "X-Luma-Final": str(int(final)),
            "X-Luma-Intent": intent,
        })

    def test_interleaved_two_seat_capture_chunks_form_independent_wavs(self):
        sessions = {seat: self.laptop.device_session(seat) for seat in ("A", "B")}
        received = {}

        def accept(seat, audio):
            received[seat] = audio
            return True

        capture_a, capture_b = "a" * 32, "b" * 32
        with patch.object(self.laptop, "speech_choice", side_effect=accept):
            self.assertEqual(self.speech_chunk("A", sessions["A"], capture_a, 0, False, b"\x01\x00\x02\x00")[0], 202)
            self.assertEqual(self.speech_chunk("B", sessions["B"], capture_b, 0, False, b"\x03\x00\x04\x00")[0], 202)
            self.assertEqual(self.speech_chunk("A", sessions["A"], capture_a, 1, True, b"\x05\x00\x06\x00")[0], 202)
            self.assertEqual(self.speech_chunk("B", sessions["B"], capture_b, 1, True, b"\x07\x00\x08\x00")[0], 202)

        self.assertEqual(set(received), {"A", "B"})
        for seat, expected in (("A", [1, 2, 5, 6]), ("B", [3, 4, 7, 8])):
            with wave.open(BytesIO(received[seat]), "rb") as audio:
                self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 16000))
                self.assertEqual(list(__import__("struct").unpack("<4h", audio.readframes(4))), expected)

    def test_mic_check_reports_capture_level_without_saving_speech_text(self):
        sessions = {seat: self.laptop.device_session(seat) for seat in ("A", "B")}
        self.laptop.mic_check = True
        with patch.object(self.laptop, "speech_choice", return_value=True):
            pcm = __import__("struct").pack("<160h", *([600] * 160))
            code, _, _ = self.speech_chunk("A", sessions["A"], "c" * 32,
                                           0, True, pcm)
        self.assertEqual(code, 202)
        capture = next(event for event in self.laptop.mic_check_events
                       if event["stage"] == "capture_received")
        self.assertEqual(capture["seat"], "A")
        self.assertEqual(capture["intent"], "answer")
        self.assertEqual(capture["seconds"], 0.01)
        self.assertEqual((capture["peak"], capture["rms"], capture["level_ok"]),
                         (600, 600, True))
        self.assertNotIn("transcript", capture)

    def test_device_audio_resamples_and_stale_completion_is_rejected(self):
        session = self.laptop.device_session("A")
        seat = self.laptop.seats["A"]
        command = seat.port.take(session)
        status, headers, payload = self.request(
            "GET", f"/device/play/A?session_id={session}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Luma-Session"], session)
        self.assertEqual(headers["X-Luma-Playback-Token"], command.playback_token)
        with wave.open(BytesIO(payload), "rb") as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 16000))
        status, _, _ = self.request("POST", "/device/complete/A", json.dumps({
            "session_id": session, "playback_token": "stale-token",
        }).encode(), {"Content-Type": "application/json"})
        self.assertEqual(status, 409)

    def test_english_tamil_replay_keeps_peer_pcm_and_token_unchanged(self):
        def wav_for(text, locale, **kwargs):
            output = BytesIO()
            sample = 1000 if locale == 'en' else -2000
            with wave.open(output, 'wb') as audio:
                audio.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                audio.writeframes(sample.to_bytes(2, 'little', signed=True) * 160)
            return output.getvalue()
        self.laptop.end('B')
        with (patch.object(self.laptop, 'seat_languages', return_value={'en':'English','ta':'Tamil'}),
              patch.object(self.laptop.ports, 'seat_content', create=True, side_effect=lambda pack, locale:pack),
              patch.object(self.laptop.ports, 'seat_messages', create=True, return_value={}),
              patch.object(self.laptop.ports, 'synthesize', side_effect=wav_for)):
            self.laptop.start('B', 'ta')
            sessions = {seat:self.laptop.device_session(seat) for seat in ('A','B')}
            code_a, headers_a, audio_a = self.request('GET', '/device/play/A?session_id='+sessions['A'])
            code_b, headers_b, audio_b = self.request('GET', '/device/play/B?session_id='+sessions['B'])
            self.assertEqual((code_a, code_b), (200,200))
            self.assertEqual((headers_a['X-Luma-Seat'],headers_a['X-Luma-Language']),('A','en'))
            self.assertEqual((headers_b['X-Luma-Seat'],headers_b['X-Luma-Language']),('B','ta'))
            peer = self.laptop.seats['B'].state
            code,_,_ = self.request('POST','/device/control',json.dumps({
                'seat':'A','session_id':sessions['A'],'action':'replay','event_id':'f'*32}).encode())
            self.assertEqual(code,202)
            self.assertEqual(self.request('GET','/device/play/A?session_id='+sessions['A'])[2],audio_a)
            code, after_headers, after = self.request('GET','/device/play/B?session_id='+sessions['B'])
            self.assertEqual(after,audio_b)
            self.assertEqual(after_headers['X-Luma-Playback-Token'], headers_b['X-Luma-Playback-Token'])
            self.assertEqual(self.laptop.seats['B'].state,peer)
            for data, value in [(audio_a,1000),(audio_b,-2000)]:
                with wave.open(BytesIO(data),'rb') as audio:
                    samples = audio.readframes(160)
                    self.assertEqual(samples,value.to_bytes(2,'little',signed=True)*160)

    def test_foreign_seat_audio_command_is_rejected(self):
        from dataclasses import replace
        session = self.laptop.device_session('A')
        command = self.laptop.sinks['A'].take(session)
        with patch.object(self.laptop,'device_audio',return_value=(replace(command,seat_id='B'),b'unused')):
            code,_,_ = self.request('GET','/device/play/A?session_id='+session)
        self.assertEqual(code,409)
        self.assertEqual(self.laptop.audio_errors['A'],'PlaybackRoutingMismatch')

    def test_speaker_gate_auth_and_stale_session(self):
        no_token = object.__new__(self.handler)
        no_token.server = self.server
        no_token.path = "/device/status/A"
        no_token.headers = Message()
        no_token.wfile = BytesIO()
        no_token.send_response = lambda status: setattr(no_token, "status", status)
        no_token.send_header = lambda *_: None
        no_token.end_headers = lambda: None
        no_token.device_get()
        self.assertEqual(no_token.status, 401)

        session = self.laptop.device_session("A")
        status, _, _ = self.request("POST", "/device/control", json.dumps({
            "seat": "A", "session_id": "old-session", "action": "next", "event_id": "c" * 32,
        }).encode(), {"Content-Type": "application/json"})
        self.assertEqual(status, 409)
        self.assertNotEqual(session, "old-session")

        self.server.speaker_isolated = False
        status, _, _ = self.request("GET", f"/device/play/A?session_id={session}")
        self.assertEqual(status, 423)

    def test_device_wav_normalizer_handles_stereo_downmix(self):
        source = BytesIO()
        with wave.open(source, "wb") as audio:
            audio.setnchannels(2)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b"\x10\x00\x30\x00" * 8)
        output = _device_wav_16k(source.getvalue())
        with wave.open(BytesIO(output), "rb") as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 16000))
            self.assertEqual(audio.getnframes(), 16)

    def test_lesson_question_interrupts_without_advancing_clip(self):
        from dataclasses import replace
        from ryze.contracts import TutorResult
        seat = self.laptop.seats["A"]
        lesson = seat.pack.lessons[0]
        seat._learner = replace(seat._learner,
                                seat=replace(seat.state, lesson_id=lesson.id),
                                playing_kind="clip")
        before = seat.state.next_clip_index
        peer = self.laptop.seats["B"].state
        session = seat.state.session_id
        with patch.object(self.laptop.queue, "submit", return_value=True) as submit:
            self.assertEqual(self.speech_chunk("A", session, "d" * 32, 0, False, b"\x01\x00", "question")[0], 202)
            self.assertIsNone(seat.state.playback_token)
            self.assertEqual(self.speech_chunk("A", session, "d" * 32, 1, True, b"\x02\x00", "question")[0], 202)
            request = submit.call_args.args[0]
            self.assertEqual(request.lesson_id, lesson.id)
            self.assertTrue(request.audio.startswith(b"RIFF"))
        self.assertIsNone(seat.state.playback_token)
        seat.deliver(TutorResult(request, lesson.hint.audio.en))
        token = seat.state.playback_token
        self.assertTrue(token)
        self.laptop.event("A", "clip_finished", token)
        self.assertEqual(seat.state.next_clip_index, before)
        self.assertEqual(self.laptop.seats["B"].state, peer)


if __name__ == "__main__":
    unittest.main()
