import json
from pathlib import Path
import tempfile
import unittest

from henhao_reels.analysis import analyze, similarity
from henhao_reels.common import AnalysisError, SourceRequired, Tools, timestamp
from henhao_reels.media import acquire, canonical_reel
from henhao_reels.scenario import make_scenario
from henhao_reels.report import html_fragment


class AnalysisTests(unittest.TestCase):
    def test_instagram_failure_requests_file_and_never_uses_auth(self):
        captured = {}
        class Blocked:
            def __init__(self, options):
                captured.update(options)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, *args, **kwargs):
                raise RuntimeError('Login required')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(SourceRequired, 'Пришлите исходный видеофайл'):
                acquire('https://www.instagram.com/reel/ABC_123/?igsh=tracking', Path(folder), Tools.load(), Blocked)
            status = json.loads((Path(folder) / 'source_required.json').read_text())
            self.assertEqual(status['status'], 'source_required')
            self.assertFalse(status['authentication_used'])
            self.assertEqual(status['url'], 'https://www.instagram.com/reel/ABC_123/')
        for key in ('username', 'password', 'cookiefile', 'cookiesfrombrowser'):
            self.assertIsNone(captured[key])
        self.assertFalse(captured['usenetrc'])

    def test_link_canonicalization(self):
        self.assertEqual(canonical_reel('https://instagram.com/reels/Ab_1-2/?foo=bar'),
                         'https://www.instagram.com/reel/Ab_1-2/')
        for source in ('https://instagram.com.evil.test/reel/X/', 'https://u:p@instagram.com/reel/X/'):
            with self.assertRaises(AnalysisError):
                canonical_reel(source)

    def test_unicode_and_unknown_subtitles(self):
        self.assertEqual(similarity('请慢点说', '请慢点说。'), 1)
        self.assertEqual(timestamp(59.9996, True), '00:01:00,000')
        meta = {'duration': 8, 'width': 1080, 'height': 1920, 'fps': 30, 'subtitle_tracks': []}
        editing = {'cuts': [], 'mean_shot_duration': 8}
        speech = {'text': '', 'segments': []}
        ocr = {'status': 'unavailable', 'frames': [{'time': 0, 'file': 'frames/0.png', 'lines': []}]}
        result = analyze(meta, editing, speech, ocr, {})
        self.assertIn('не установлено', result['subtitles']['verdict'])
        self.assertEqual(result['subtitles']['sampled_frame_match_ratio'], 0)
        scenario = make_scenario(speech, result, Tools.load().rules)
        self.assertEqual(scenario['lesson']['chinese'], '请慢点说。')
        self.assertIn('не определена', scenario['selection_basis'])
        self.assertEqual(scenario['shots'][0]['start'], 0)
        self.assertEqual(scenario['shots'][-1]['end'], 30)

    def test_hook_does_not_take_words_after_three_seconds(self):
        speech = {'text': 'Как учить китайский? Сохраните.', 'segments': [
            {'start': 0, 'end': 5, 'text': 'Как учить китайский? Сохраните.', 'words': [
                {'word': 'Как ', 'start': 0., 'end': .4}, {'word': 'учить ', 'start': .4, 'end': 1.},
                {'word': 'китайский? ', 'start': 1., 'end': 2.}, {'word': 'Сохраните.', 'start': 4., 'end': 5.}]}]}
        result = analyze({'duration': 5, 'width': 1080, 'height': 1920, 'fps': 30, 'subtitle_tracks': []},
                         {'cuts': [], 'mean_shot_duration': 5}, speech, {'status': 'skipped', 'frames': []}, {})
        self.assertNotIn('Сохраните', result['hook']['speech'])
        self.assertEqual(result['hook']['type_hypothesis'], 'вопрос')

    def test_matching_subtitles_and_geometry_are_evidence_not_certainty(self):
        speech = {'text': 'Хочется кофе?', 'segments': [{'start': 0, 'end': 2, 'text': 'Хочется кофе?', 'words': []}]}
        ocr = {'status': 'completed', 'frames': [{'time': 1, 'file': 'frames/0.png', 'lines': [
            {'text': 'Хочется кофе?', 'confidence': .95, 'box': {'x': .1, 'y': .9, 'width': .6, 'height': .04}}]}]}
        result = analyze({'duration': 8, 'width': 1080, 'height': 1920, 'fps': 30, 'subtitle_tracks': []},
                         {'cuts': [], 'mean_shot_duration': 8}, speech, ocr, {})
        self.assertEqual(result['subtitles']['probable_subtitle_observations'], 1)
        self.assertTrue(result['subtitles']['events'][0]['safe_area_risk'])
        self.assertIn('проверка', result['subtitles']['verdict'])
        scenario = make_scenario(speech, result, Tools.load().rules)
        self.assertEqual(scenario['topic'], 'coffee')
        self.assertIn('8.00', scenario['pace_note'])

    def test_untrusted_text_cannot_execute_in_html_report(self):
        rendered = html_fragment('| Текст |\n| --- |\n| <script>alert(1)</script> |\n\n- Пункт')
        self.assertNotIn('<script>', rendered)
        self.assertIn('&lt;script&gt;', rendered)
        self.assertEqual(rendered.count('<div'), rendered.count('</div>'))


if __name__ == '__main__':
    unittest.main()
