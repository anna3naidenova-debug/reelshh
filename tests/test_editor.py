import json
from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from henhao_reels.common import ROOT, AnalysisError, Tools, run, write_json
from henhao_reels.editor import asset, export, prepare, validate_captions
from henhao_reels.editor_ass import build_ass, literal
from henhao_reels.editor_style import load_style, wrap
from henhao_reels.timeline import keep_intervals, map_captions, map_time


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.style, self.font = load_style(Tools.load().rules)

    def test_remove_silence_protect_quiet_chinese_word_and_frame_alignment(self):
        keep = keep_intervals(7, [[1, 5]], [[2.3, 2.8]], self.style)
        self.assertLess(keep[-1]['end'], 7)
        # A low-volume syllable inside measured silence must survive in full.
        self.assertTrue(any(s['source_start'] <= 2.3 and s['source_end'] >= 2.8 for s in keep))
        for s in keep:
            self.assertAlmostEqual(s['source_start']*30, round(s['source_start']*30))
            self.assertAlmostEqual((s['source_end']-s['source_start'])*30, s['frames'])
        self.assertAlmostEqual(map_time(2.8, keep)-map_time(2.3, keep), .5)
        self.assertTrue(all(b['start'] == a['end'] for a, b in zip(keep, keep[1:])))

    def test_disabled_removal_and_mapping(self):
        keep = keep_intervals(4, [[0, 4]], [], self.style, remove=False)
        self.assertEqual(len(keep), 1)
        self.assertEqual(map_time(1.25, keep), 1.25)
        caps = map_captions([{'start': 1, 'end': 2, 'text': '你好', 'words': [{'start': 1.2, 'end': 1.5, 'word': '你好'}]}], keep)
        self.assertEqual(caps[0]['words'][0]['start'], 1.2)

    def test_outer_silence_does_not_leave_orphan_clips(self):
        keep = keep_intervals(5, [[0, 1], [4, 5]], [[1, 4]], self.style)
        self.assertEqual(len(keep), 1)
        self.assertGreater(keep[0]['source_start'], .8)
        self.assertLess(keep[0]['source_end'], 4.2)

    def test_multilingual_glyphs_wrap_and_no_silent_shrinking(self):
        self.font.check('HĚN HĂO 你好 lǜ nǚ mā má mǎ mà Привет')
        self.assertEqual(wrap('你好', self.font, 112, 700), ['你好'])
        with self.assertRaises(AnalysisError):
            wrap('длинноесловобезпробелов'*10, self.font, 56, 700)
        with self.assertRaises(AnalysisError):
            self.font.check(chr(0x10ffff))

    def test_reject_bad_word_times_overlaps_and_missing_rights(self):
        for captions in ([{'start': 1, 'end': 2, 'text': 'x', 'words': [{'start': 0, 'end': 1, 'word': 'x'}]}],
                         [{'start': 1, 'end': 2, 'text': 'x'}, {'start': 1.5, 'end': 3, 'text': 'y'}],
                         [{'start': float('nan'), 'end': 2, 'text': 'x'}]):
            with self.assertRaises(AnalysisError):
                validate_captions(captions, 4, self.font)
        with self.assertRaises(AnalysisError):
            asset({'path': 'x'}, Path('.'))
        self.assertNotIn('{', literal('{\\pos(0,0)}test'))
        self.assertNotIn('\\', literal('{\\pos(0,0)}test'))

    def test_layout_overflow_is_actionable(self):
        plan = {'duration': 3, 'titles': [], 'cards': [],
                'captions': [{'start': 0, 'end': 2, 'text': 'слово '*80}]}
        with self.assertRaises(AnalysisError):
            build_ass(plan, self.style, self.font)


class EditingIntegrationTests(unittest.TestCase):
    def test_linked_edit_av_mapping_review_gate_export_and_mutation_gate(self):
        tools = Tools.load()
        with tempfile.TemporaryDirectory(prefix='henhao-edit-') as tmp:
            base = Path(tmp)
            source = base/'source with space.mp4'
            # 24 FPS landscape -> 30 FPS portrait; known red/blue change and two tone bursts.
            run([tools.exe('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=320x240:r=24:d=2.4',
                 '-f', 'lavfi', '-i', 'color=blue:s=320x240:r=24:d=2.4',
                 '-f', 'lavfi', '-i', "aevalsrc=0.15*sin(2*PI*440*t)*between(t\\,0.5\\,1.3)+0.15*sin(2*PI*660*t)*between(t\\,2.7\\,4):s=48000:d=4.8",
                 '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', '-map', '2:a',
                 '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', source])
            rights = {'source': 'Generated test fixture', 'permission': 'Original procedural test signals'}
            project = {'version': 1, 'mode': 'linked', 'videos': [{'path': source.name, 'rights': rights}],
                       'captions': [{'start': .5, 'end': 1.3, 'text': 'Привет', 'words': [{'start': .5, 'end': 1.3, 'word': 'Привет'}]},
                                    {'start': 2.7, 'end': 4, 'text': '你好', 'words': [{'start': 2.7, 'end': 4, 'word': '你好'}]}],
                       'titles': [{'start': 0, 'end': 4.7, 'text': 'Проверка монтажа'}],
                       'cards': [{'start': 2.7, 'end': 4, 'hanzi': '你好', 'pinyin': 'nǐ hǎo', 'translation': 'Привет'}]}
            project_path = base/'project.json'
            write_json(project_path, project)
            job = prepare(project_path, base/'jobs', tools)
            plan = json.loads((job/'plan.json').read_text())
            self.assertGreater(plan['removed_seconds'], 1)
            self.assertTrue((job/'preview.html').is_file())
            self.assertFalse((job/'final.mp4').exists())
            # Video identity at each mapped spoken sample: edits must preserve both modalities.
            for source_time, dominant in ((.8, 0), (3.2, 2)):
                at = map_time(source_time, plan['keep'])
                import subprocess
                sample = subprocess.run([str(tools.exe('ffmpeg')), '-v', 'error', '-ss', str(at), '-i', str(job/'preview.mp4'),
                                         '-vf', 'crop=2:2:0:0,format=rgb24', '-frames:v', '1', '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
                rgb = np.frombuffer(sample, dtype=np.uint8).reshape(-1, 3).mean(axis=0)
                self.assertEqual(int(rgb.argmax()), dominant, rgb)
            # Sample inside the panel, away from text/edges and H.264 chroma ringing.
            # The blue background must remain visible through the configured backing.
            panel = subprocess.run([str(tools.exe('ffmpeg')), '-v', 'error', '-ss', str(map_time(3.2, plan['keep'])),
                                    '-i', str(job/'preview.mp4'), '-vf', 'crop=16:16:60:710,format=rgb24',
                                    '-frames:v', '1', '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
            panel_rgb = np.frombuffer(panel, dtype=np.uint8).reshape(-1, 3).mean(axis=0)
            self.assertGreater(panel_rgb[2], 32, panel_rgb)
            self.assertLess(panel_rgb[2], 65, panel_rgb)
            with wave.open(str(job/'edited_voice.wav')) as wav:
                audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2').astype(float)
                sr = wav.getframerate()
            for source_time, hz in ((.8, 440), (3.2, 660)):
                at = map_time(source_time, plan['keep'])
                window = audio[round(at*sr):round((at+.1)*sr)]
                spectrum = np.abs(np.fft.rfft(window))
                freq = np.fft.rfftfreq(len(window), 1/sr)[spectrum.argmax()]
                self.assertAlmostEqual(freq, hz, delta=12)
            with self.assertRaises(AnalysisError):
                export(job, tools, False)
            final = export(job, tools, True)
            checks = json.loads(final.with_suffix('.checks.json').read_text())
            self.assertTrue(checks['passed'], checks)
            with self.assertRaises(AnalysisError):
                export(job, tools, True)
            # Separate voiceover, cover->contain, explicit B-roll anchors, local music/SFX.
            voiced = dict(project, mode='voiceover', voiceover={'path': source.name, 'rights': rights},
                          videos=[{'path': source.name, 'rights': rights, 'fit': 'contain'}],
                          music={'path': source.name, 'rights': rights},
                          sound_effects=[{'path': source.name, 'rights': rights, 'at': 2.7}],
                          shots=[{'caption': 0, 'video': 0, 'source_start': 0, 'loop': True},
                                 {'caption': 1, 'video': 0, 'source_start': 2.4, 'loop': True}])
            voiced_path = base/'voiceover.json'
            write_json(voiced_path, voiced)
            voice_job = prepare(voiced_path, base/'jobs', tools)
            voice_plan = json.loads((voice_job/'plan.json').read_text())
            self.assertEqual(len(voice_plan['shots']), 2)
            self.assertAlmostEqual(voice_plan['extra_audio'][1]['at'], map_time(2.7, voice_plan['keep']))
            self.assertTrue(json.loads((voice_job/'preview.checks.json').read_text())['passed'])
            # Preserve the exported result, then test invalidation in a separate preview directory.
            altered = base/'altered'
            shutil = __import__('shutil')
            altered.mkdir()
            (altered/'preview_manifest.json').write_text((job/'preview_manifest.json').read_text())
            (job/'overlay.ass').write_text((job/'overlay.ass').read_text()+'\n')
            with self.assertRaisesRegex(AnalysisError, 'изменился файл'):
                export(altered, tools, True)

    @unittest.skipUnless(Path('/usr/bin/say').is_file() and (Path.home()/'.cache/whisper/tiny.pt').is_file(),
                         'Нужны локальные macOS say и уже установленная Whisper tiny')
    def test_real_local_speech_whisper_to_dynamic_preview(self):
        tools = Tools.load()
        with tempfile.TemporaryDirectory(prefix='henhao-asr-') as tmp:
            base = Path(tmp)
            run(['/usr/bin/say', '-v', 'Milena', '-r', '150', '-o', base/'voice.aiff',
                 'Привет! Учим китайский язык. Повторите за мной.'])
            run([tools.exe('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'color=0x0D141C:s=240x426:r=30:d=1',
                 '-c:v', 'libx264', '-preset', 'ultrafast', base/'video.mp4'])
            rights = {'source': 'Generated integration fixture', 'permission': 'Internal local technical test'}
            project = {'version': 1, 'mode': 'voiceover', 'videos': [{'path': 'video.mp4', 'rights': rights}],
                       'voiceover': {'path': 'voice.aiff', 'rights': rights}, 'asr': {'model': 'tiny', 'language': 'ru'}}
            write_json(base/'project.json', project)
            # Exercise the real launcher path: CLI configures PATH for Whisper's ffmpeg.
            run([tools.exe('python'), ROOT/'reels_cli.py', 'edit', base/'project.json', '--output', base/'jobs'])
            job = next((base/'jobs').iterdir())
            speech = json.loads((job/'transcript.json').read_text())
            self.assertEqual(speech['model'], 'tiny')
            self.assertTrue(speech['text'].strip())
            plan = json.loads((job/'plan.json').read_text())
            self.assertTrue(any(c.get('words') for c in plan['captions']))
            self.assertTrue(json.loads((job/'preview.checks.json').read_text())['passed'])


if __name__ == '__main__':
    unittest.main()
