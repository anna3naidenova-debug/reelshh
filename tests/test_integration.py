import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from henhao_reels.common import ROOT, Tools
from tools.make_demo import make_demo


class PipelineTest(unittest.TestCase):
    def test_silent_video_cuts_ocr_reports_and_no_fabricated_speech(self):
        with tempfile.TemporaryDirectory(prefix='henhao-integration-') as folder:
            base = Path(folder)
            video = make_demo(base / 'demo.mp4')
            result = subprocess.run([str(Tools.load().exe('python')), str(ROOT / 'reels_cli.py'),
                                     'analyze', str(video), '--output', str(base / 'reports')],
                                    capture_output=True, text=True, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            output = next((base / 'reports').iterdir())
            data = json.loads((output / 'analysis.json').read_text())
            self.assertEqual(data['speech']['status'], 'quiet_audio')
            self.assertEqual(data['speech']['segments'], [])
            cuts = [c['time'] for c in data['editing']['cuts']]
            self.assertEqual(len(cuts), 3, cuts)
            for actual, expected in zip(cuts, (2, 4, 6)):
                self.assertAlmostEqual(actual, expected, delta=.06)
            self.assertEqual(data['ocr']['status'], 'completed', data['ocr'])
            text = ' '.join(e['text'] for e in data['analysis']['subtitles']['events'])
            self.assertIn('请', text)
            self.assertTrue('медленнее' in text.lower() or 'говорите' in text.lower(), text)
            self.assertGreaterEqual(sum(f['time'] < 3 for f in data['frames']), 6)
            for name in ('report.html', 'report.md', 'scenario.md', 'scenario.json', 'transcript.srt',
                         'transcript.vtt', 'ocr.json', 'rules_snapshot.md', 'tools_snapshot.md'):
                self.assertTrue((output / name).is_file(), name)


if __name__ == '__main__':
    unittest.main()
