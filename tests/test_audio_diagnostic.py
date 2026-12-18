"""Test the standalone tone server's real firmware protocol without binding sockets."""
from email.message import Message
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch
from tools.esp32_audio_test import main


class AudioDiagnosticTests(TestCase):
    def test_speaker_contract_and_authentication(self):
        with (patch('sys.argv', ['audio-test', '--mode', 'speaker', '--seat', 'A', '--headphones-disconnected']),
              patch.dict('os.environ', {'RYZE_DEVICE_TOKEN': 'diagnostic-test-token-123'}),
              patch('tools.esp32_audio_test.ThreadingHTTPServer') as server):
            main()
        handler = server.call_args.args[1]
        def get(path, token='diagnostic-test-token-123'):
            h = object.__new__(handler)
            h.path = path; h.headers = Message(); h.headers['X-Luma-Token'] = token
            h.wfile = BytesIO(); codes=[]; headers={}
            h.send_response = codes.append; h.send_header = headers.__setitem__; h.end_headers = lambda:None
            h.do_GET()
            return codes[0], headers, h.wfile.getvalue()
        code, _, data = get('/device/status/A')
        self.assertEqual(code, 200)
        self.assertIn(b'"audio_mode":"speaker"', data)
        status = json.loads(data)
        code, headers, wav = get('/device/play/A?session_id=' + status['session_id'])
        self.assertEqual(code, 200)
        self.assertEqual(headers['X-Luma-Audio-Mode'], 'speaker')
        self.assertEqual(headers['X-Luma-Speaker-Isolated'], '0')
        self.assertTrue(wav.startswith(b'RIFF'))
        self.assertFalse(json.loads(get('/device/status/B')[2])['playback_token'])
        self.assertEqual(get('/device/status/A', 'wrong-token')[0], 403)

    def test_physical_replay_only_requeues_its_selected_seat(self):
        with (patch('sys.argv',['audio-test','--seat','both','--speaker-isolated','--tone-seconds','1']),
              patch.dict('os.environ',{'RYZE_DEVICE_TOKEN':'diagnostic-test-token-123'}),
              patch('tools.esp32_audio_test.ThreadingHTTPServer') as server):
            main()
        handler=server.call_args.args[1]
        def request(method,path,body=None):
            h=object.__new__(handler);h.path=path;h.headers=Message();h.headers['X-Luma-Token']='diagnostic-test-token-123'
            payload=json.dumps(body).encode() if body is not None else b''
            h.headers['Content-Length']=str(len(payload));h.rfile=BytesIO(payload);h.wfile=BytesIO()
            statuses=[];headers={};h.send_response=statuses.append;h.send_header=headers.__setitem__;h.end_headers=lambda:None
            getattr(h,'do_'+method)();return statuses[0],headers,h.wfile.getvalue()
        a=json.loads(request('GET','/device/status/A')[2]);b=json.loads(request('GET','/device/status/B')[2])
        body={'seat':'A','session_id':a['session_id'],'action':'replay','event_id':'a'*32}
        self.assertEqual(request('POST','/device/control',body)[0],202)
        after_a=json.loads(request('GET','/device/status/A')[2]);after_b=json.loads(request('GET','/device/status/B')[2])
        self.assertNotEqual(after_a['playback_token'],a['playback_token'])
        self.assertEqual(after_b,b)
        self.assertEqual(request('POST','/device/complete/A',a)[0],409)
        self.assertEqual(request('POST','/device/control',body)[0],202)
        self.assertEqual(json.loads(request('GET','/device/status/A')[2]),after_a)
        _,headers,wav=request('GET','/device/play/A?session_id='+a['session_id'])
        self.assertEqual((headers['X-Luma-Seat'],headers['X-Luma-Language']),('A','diagnostic'))
        self.assertTrue(wav.startswith(b'RIFF'))

    def test_physical_confirmations_required(self):
        for args in [[], ['--mode','speaker'], ['--mode','speaker','--seat','both','--headphones-disconnected']]:
            with patch('sys.argv',['audio-test',*args]), self.assertRaises(SystemExit):
                main()
