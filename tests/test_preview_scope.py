from copy import deepcopy
from dataclasses import asdict, replace
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

from ryze.app import Laptop, serve
from ryze.contracts import Source, Span, Bilingual, Assessment, AssessmentItem, LessonPackV2, Option
from ryze.fixtures import FixturePorts, FRACTIONS, fixture_pack
from ryze.generation import PackError, PracticeReviewError
from ryze.local_services import LocalServices, RuntimeConfig
from ryze.teaching_scope import instructional_sections, missing_sections

WATER = '''THE WATER CYCLE
Water moves continuously between the surface of Earth and the atmosphere.
EVAPORATION
When sunlight warms liquid water, it changes into water vapor through evaporation.
CONDENSATION
When moist air cools, water vapor changes into tiny liquid droplets through condensation.
PRECIPITATION
Water falls from clouds as precipitation, including rain, snow, sleet, and hail.
COLLECTION AND RUNOFF
Water collects in rivers and lakes or flows across land as runoff.
TRANSPIRATION
Plants release water vapor through tiny openings in leaves through transpiration.
WHY THE WATER CYCLE MATTERS
The cycle moves water around Earth and supports plants, animals, and humans.
PRACTICE QUESTIONS
What is evaporation and how does it differ from condensation?
ANSWER KEY
Evaporation changes liquid to vapor and condensation changes vapor to liquid.
'''


class PreviewScopeTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.ports = LocalServices(RuntimeConfig(scratch=self.root / 'transient'))

    def test_outline_excludes_quiz_and_detects_missing_processes(self):
        sections = instructional_sections(WATER)
        self.assertEqual(len(sections), 7)
        self.assertNotIn('ANSWER KEY', [section['title'] for section in sections])
        section = sections[0]
        span = Span('input', section['start'], section['end'], WATER[section['start']:section['end']])
        self.assertIn('EVAPORATION', missing_sections(sections, (span,)))
        self.assertEqual(instructional_sections('A plain paragraph about any subject.'), ())
        self.assertEqual(len(instructional_sections('EVAPORATION\nLiquid water becomes vapor.\nCONDENSATION\nWater vapor becomes liquid.')), 2)

    def test_pdf_furniture_and_diagram_labels_are_not_required_sections(self):
        text = ("FOR EXCELLENCE\nPage one has some introductory text.\n"
                "C6H1206\nCarbon dioxide plus water\nCO2\nCarbon dioxide\n"
                "FOR EXCELLENCE\nPage two has some introductory text.\n"
                "SUNLIGHT\nSunlight provides energy for photosynthesis in plant leaves.\n"
                "ATP\nATP carries chemical energy used by cells.\n"
                "FOR EXCELLENCE\nPage three has some introductory text.\n"
                "ADP\nPSI\nH20\nWater molecule label\n")
        titles = [section['title'] for section in instructional_sections(text)]
        self.assertEqual(titles, ['SUNLIGHT', 'ATP'])

    def test_generation_requires_coverage_before_translation_and_omits_answer_bank(self):
        source = Source.create('input', WATER)
        self.ports._joint_generation = False
        clip = {'text': WATER.splitlines()[1], 'evidence': [{'segment': 0}]}
        draft = {'id': 'water', 'levels': 1, 'placement': [], 'lessons': [{
            'id': 'lesson', 'level': 1, 'title': 'Water', 'prerequisite': None,
            'clips': [deepcopy(clip) for _ in range(7)], 'hint': deepcopy(clip)}]}
        with (patch.object(self.ports, '_llm', side_effect=[{'usable': True}, draft]) as model,
              patch.object(self.ports, '_localize_fields') as translate):
            with self.assertRaisesRegex(PackError, 'Teaching omits instructional sections: EVAPORATION'):
                self.ports.generate(source, ('en', 'es'))
        translate.assert_not_called()
        request = model.call_args.args[1]
        self.assertEqual(len(request['required_sections']), 7)
        self.assertFalse(any('What is evaporation' in excerpt[1] for excerpt in request['excerpts']))

    def test_existing_intro_only_preview_fails_coverage_before_model_review(self):
        base = fixture_pack(False)
        section = instructional_sections(WATER)[0]
        span = Span('input', section['start'], section['end'], WATER[section['start']:section['end']])
        lesson = replace(base.lessons[0], clips=(replace(base.lessons[0].clips[0], evidence=(span,)),))
        pack = replace(base, sources=(Source.create('input', WATER),), lessons=(lesson,))
        with patch.object(self.ports, '_llm') as qwen:
            with self.assertRaisesRegex(PackError, 'CONDENSATION'):
                self.ports.verify(pack)
        qwen.assert_not_called()

    def test_practice_solver_only_receives_spoken_teaching_not_full_source_facts(self):
        base = fixture_pack(False)
        lesson = base.lessons[0]
        source = Source.create('input', base.sources[0].text + ' Evaporation changes liquid water into vapor.')
        start = source.text.index('Evaporation')
        extra = Span('input', start, len(source.text), source.text[start:])
        item = AssessmentItem('question', 'problem', 'mcq', Bilingual('What is evaporation?', 'Evaporación?'),
            (extra,), 'uploaded', lesson.hint.text, lesson.hint.text,
            (Option('1', Bilingual('Liquid to vapor', 'Líquido a vapor')), Option('2', Bilingual('Freezing', 'Congelación'))), '1')
        pack = LessonPackV2(base.id, base.revision, (source,), base.levels, (), (lesson,), (Assessment(lesson.id, (item,)),))
        with patch.object(self.ports, '_llm', return_value={'answers': ['__none__']}) as model:
            with self.assertRaises(PracticeReviewError):
                self.ports.verify(pack)
        payload = model.call_args.args[1]
        self.assertEqual(payload['evidence'], [clip.text.en for clip in lesson.clips])
        self.assertNotIn(extra.quote, payload['evidence'])

    def test_native_form_posts_both_languages_and_preview_shows_tamil_audio_and_text(self):
        laptop = Laptop(self.root, FixturePorts(), None, device_mode=True)
        self.addCleanup(laptop.close)
        # Exercise the actual localization adapter with a test translator; WAVs here are explicit fixtures.
        self.ports.translator = type('Translator', (), {'translate_batch': lambda _, texts, *a, **k: tuple('தமிழ் ' + t for t in texts)})()
        with (patch.object(laptop, 'seat_languages', return_value={'en': 'English', 'ta': 'Tamil'}),
              patch.object(laptop.ports, 'seat_content', create=True, side_effect=self.ports.seat_content),
              patch('ryze.app.ThreadingHTTPServer') as factory):
            server = factory.return_value.__enter__.return_value
            server.server_port = 8765
            serve(laptop, 8765)
            handler = factory.call_args.args[1]
            h = object.__new__(handler); h.server = server; h.path = '/facilitator'; h.headers = Message()
            h.headers['Host'] = '127.0.0.1:8765'
            payload = urlencode({'action': 'preview', 'source': FRACTIONS, 'languages': ['en', 'ta']}, doseq=True).encode()
            h.headers['Content-Length'] = str(len(payload)); h.rfile = BytesIO(payload); h.wfile = BytesIO()
            status = []; h.send_response = status.append; h.send_header = lambda *a: None; h.end_headers = lambda:None
            h.do_POST()
        self.assertEqual(status, [200])
        html = h.wfile.getvalue().decode()
        self.assertIn('Prepared lesson languages: English, Tamil', html)
        self.assertIn('lang="ta"', html)
        self.assertIn('தமிழ்', html)
        self.assertIn('delivery-ta.wav', html)
        self.assertIn('Placement questions', html)
        self.assertIn('தமிழ் How many equal parts', html)
        record, = list((self.root/'reviews').glob('*/delivery.json'))
        delivery = json.loads(record.read_text())
        self.assertEqual(delivery['languages'], ['en', 'ta'])
        self.assertTrue((self.root/delivery['samples']['ta']).read_bytes().startswith(b'RIFF'))
        # Quick previews have no extraction sidecar, but their saved review is still viewable.
        g = object.__new__(handler); g.server = server; g.path = '/sources/review/' + record.parent.name
        g.headers = h.headers; g.wfile = BytesIO(); codes = []
        g.send_response = codes.append; g.send_header = lambda *a:None; g.end_headers = lambda:None
        with patch.object(laptop, 'seat_languages', return_value={'en':'English','ta':'Tamil'}):
            g.do_GET()
        self.assertEqual(codes, [200])
        self.assertIn('தமிழ்', g.wfile.getvalue().decode())


    def test_output_choices_survive_reload_and_mode_confirmation(self):
        import shutil, subprocess
        if not shutil.which('node'):
            self.skipTest('Node unavailable')
        program = r'''
const vm = require('node:vm'), fs = require('node:fs'), assert = require('node:assert/strict');
const code = fs.readFileSync('static/sources.js', 'utf8').split('/* Source documents remain data:')[0];
const saved = {};
function page(mode) {
  const events = {}, inputs = [
    {value:'en',checked:true,parentElement:{textContent:'English'}},
    {value:'ta',checked:false,parentElement:{textContent:'Tamil'}}];
  const elements = {
    'lesson-generation-settings': {dataset:{audioMode:mode},addEventListener:(key,fn)=>events[key]=fn},
    'lesson-generation-form': {addEventListener:(key,fn)=>events[key]=fn},
    'question-mode':{value:'standard'}, 'lesson-length':{value:'source'}, 'lesson-language-summary':{textContent:''}};
  const context = {document:{getElementById:key=>elements[key],querySelectorAll:s=>s.includes(':checked')?inputs.filter(i=>i.checked):inputs},
    localStorage:{getItem:key=>saved[key]||null,setItem:(key,value)=>saved[key]=value}};
  vm.createContext(context); vm.runInContext(code,context); context.setupLessonSettings();
  return {context,inputs,elements,events};
}
let first=page('headphones'); first.inputs[1].checked=true; first.events.change();
let restored=page('headphones');
assert.equal(JSON.stringify(restored.context.lessonSettings().languages),JSON.stringify(['en','ta']));
assert.match(restored.elements['lesson-language-summary'].textContent,/English, Tamil/);
let speaker=page('speaker'); speaker.inputs[0].checked=false; speaker.inputs[1].checked=true; speaker.events.change();
assert.equal(JSON.stringify(page('headphones').context.lessonSettings().languages),JSON.stringify(['en','ta']));
restored.inputs.forEach(i=>i.checked=false); let prevented=false;
restored.events.submit({preventDefault:()=>prevented=true}); assert.ok(prevented);
'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_complete_outline_can_generate_without_forcing_a_subject_template(self):
        sections = instructional_sections(WATER)
        clips = [{'text': WATER[s['start']:s['end']].strip(), 'evidence': [{'segment': index}]}
                 for index, s in enumerate(sections)]
        draft = {'id': 'water', 'levels': 1, 'placement': [], 'lessons': [{
            'id': 'lesson', 'level': 1, 'title': 'Water cycle', 'prerequisite': None,
            'clips': clips, 'hint': {'text': 'Think about the stages of the cycle.', 'evidence': [{'segment': 0}]}}]}
        def localize(slots, deadline):
            for record, key in slots:
                record[key] = {'en': record[key], 'es': record[key]}
        with (patch.object(self.ports, '_llm', side_effect=[{'usable': True}, draft]),
              patch.object(self.ports, '_localize_fields', side_effect=localize)):
            pack = self.ports.generate(Source.create('input', WATER), ('en', 'es'))
        self.assertEqual(missing_sections(sections, (s for l in pack.lessons for c in l.clips for s in c.evidence)), [])
