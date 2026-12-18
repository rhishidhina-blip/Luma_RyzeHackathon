"""HTTP/markup contracts for the product site and the real local application tabs."""
from email.message import Message
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ryze.app import Laptop, serve
from ryze.fixtures import FixturePorts, FRACTIONS


class Markup(HTMLParser):
    def __init__(self, text):
        super().__init__(); self.ids=[]; self.links=[]; self.current=[]; self.mains=0
        self.feed(text)
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if 'id' in attrs:self.ids.append(attrs['id'])
        if tag=='a':
            self.links.append(attrs.get('href',''))
            if attrs.get('aria-current')=='page':self.current.append(attrs['href'])
        if tag=='main':self.mains+=1


class CompetitionSiteTests(unittest.TestCase):
    def setUp(self):
        self.folder=TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        self.laptop=Laptop(Path(self.folder.name),FixturePorts(),None);self.addCleanup(self.laptop.close)
        with patch('ryze.app.ThreadingHTTPServer') as factory:
            self.server=factory.return_value.__enter__.return_value
            self.server.server_port=8765;serve(self.laptop,8765)
        self.handler=factory.call_args.args[1]

    def get(self,path,host='127.0.0.1:8765'):
        h=object.__new__(self.handler);h.server=self.server;h.path=path;h.headers=Message()
        h.headers['Host']=host;h.wfile=BytesIO();codes=[];headers={}
        h.send_response=codes.append;h.send_header=headers.__setitem__;h.end_headers=lambda:None
        h.do_GET();return codes[0],headers,h.wfile.getvalue()

    def test_shared_navigation_and_accessible_distinct_pages(self):
        for path,active in [('/','/'),('/facilitator','/facilitator'),('/learner','/learner')]:
            with self.subTest(path=path):
                code,_,body=self.get(path);self.assertEqual(code,200)
                text=body.decode();parsed=Markup(text)
                self.assertEqual(parsed.mains,1);self.assertEqual(len(parsed.ids),len(set(parsed.ids)))
                self.assertEqual(parsed.current,[active])
                self.assertTrue({'/','/facilitator','/learner'}<=set(parsed.links))
                self.assertIn('Skip to content',text)
                self.assertIn('Scripted fixture mode',text)
                self.assertEqual('product-page' in text,path=='/')
                self.assertEqual('/static/app.css' in text,path!='/')
        home=self.get('/')[2]
        for id in ['experience','languages','architecture','access','film','demo-language']:
            self.assertIn(f'id="{id}"'.encode(),home)
        self.assertIn(b'not deployment locations',home)
        self.assertIn(b'not a live AI conversation',home)

    def test_prepared_audio_routes_and_local_asset_boundary(self):
        for path in ['/static/luma.css','/static/app.css','/static/luma.js','/static/sources.js']:
            self.assertEqual(self.get(path)[0],200)
        code,_,body=self.get('/static/demo/languages.json');self.assertEqual(code,200)
        for locale in json.loads(body):
            code,headers,wav=self.get(f'/static/demo/{locale}.wav')
            self.assertEqual((code,headers['Content-Type']),(200,'audio/wav'))
            self.assertTrue(wav.startswith(b'RIFF'))
        self.assertEqual(self.get('/static/demo/../../AGENTS.md')[0],404)
        self.assertEqual(self.get('/',host='attacker.invalid')[0],400)

    def test_async_session_versions_are_independent_and_redacted(self):
        self.laptop.store.import_text(FRACTIONS,self.laptop.ports,approve=True)
        self.laptop.start('A','en')
        before=json.loads(self.get('/session-status?seat=A')[2])
        self.laptop.start('B','es')
        self.assertEqual(json.loads(self.get('/session-status?seat=A')[2]),before)
        state=self.laptop.seats['A'].state
        self.laptop.event('A','clip_finished',state.playback_token)
        after=json.loads(self.get('/session-status?seat=A')[2])
        self.assertNotEqual(before,after);self.assertEqual(set(after),{'version'})
        self.assertEqual(len(after['version']),64)
        self.assertEqual(self.get('/session-status?seat=unknown')[0],400)
        page=self.get('/learner?seat=A')[2]
        self.assertIn(b'id="session-watch"',page)
        self.assertIn(b'value="A confirm" disabled',page)

    def test_generation_settings_and_async_button_focus_contract(self):
        page = self.get('/facilitator')[2]
        for name in (b'name="languages"', b'name="questions"', b'name="length"'):
            self.assertIn(name, page)
        self.assertIn(b'value="extended"', page)
        code = Path('static/luma.js').read_text()
        self.assertIn("matches('input,textarea,select')", code)
        self.assertNotIn("matches('input,textarea,select,button')", code)

    def test_inline_app_scripts_parse_as_javascript(self):
        import re,shutil,subprocess
        if not shutil.which('node'):self.skipTest('Node unavailable for JavaScript syntax checks')
        for route in ['/facilitator','/learner']:
            text=self.get(route)[2].decode()
            for script in re.findall(r'<script>(.*?)</script>',text,re.S):
                parsed=subprocess.run(['node','--check'],input=script.encode(),capture_output=True)
                self.assertEqual(parsed.returncode,0,parsed.stderr.decode())

    def test_quick_pdf_import_reuses_native_ocr_extraction_and_exposes_warnings(self):
        h=object.__new__(self.handler);h.server=self.server;h.path='/source/pdf';h.headers=Message()
        payload=b'%PDF-test';h.headers['Host']='127.0.0.1:8765'
        h.headers['Content-Type']='application/pdf';h.headers['Content-Length']=str(len(payload))
        h.rfile=BytesIO(payload);h.wfile=BytesIO();codes=[];headers={}
        h.send_response=codes.append;h.send_header=headers.__setitem__;h.end_headers=lambda:None
        with patch.object(self.laptop.sources.ingestion,'extract',return_value={
            'text':'Extracted text for review.','warnings':['Check OCR mathematics.']}) as extract:
            h.do_POST()
        self.assertEqual(codes,[200]);self.assertEqual(h.wfile.getvalue(),b'Extracted text for review.')
        self.assertEqual(json.loads(headers['X-Luma-Extraction-Warnings']),['Check OCR mathematics.'])
        extract.assert_called_once_with('source.pdf',payload,'en')
