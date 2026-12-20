import argparse
from datetime import datetime, timezone
from importlib.metadata import version
import os
from pathlib import Path
import sys
from uuid import uuid4

from . import media
from .analysis import analyze
from .common import ROOT, AnalysisError, SourceRequired, Tools, run, write_json
from .ocr import compile_ocr, recognize
from .report import render
from .scenario import LESSONS, make_scenario
from .speech import export_transcript, transcribe


def positive(value):
    number = float(value)
    if not 0 < number < 100000:
        raise argparse.ArgumentTypeError('Нужно положительное конечное число.')
    return number


def fraction(value):
    number = float(value)
    if not 0 < number < 1:
        raise argparse.ArgumentTypeError('Порог должен быть между 0 и 1.')
    return number


def parser():
    p = argparse.ArgumentParser(description='Локальный анализ и монтаж Reels HĚN HĂO. Без платных API.')
    commands = p.add_subparsers(dest='command', required=True)
    commands.add_parser('doctor', help='Проверить инструменты и локальный OCR')
    edit = commands.add_parser('edit', help='Смонтировать JSON-проект и создать предпросмотр')
    edit.add_argument('project', type=Path)
    edit.add_argument('--output', type=Path, default=ROOT/'output')
    export = commands.add_parser('export', help='Финальный экспорт после проверки предпросмотра')
    export.add_argument('job', type=Path, help='Каталог edit-… с preview.html')
    export.add_argument('--reviewed', action='store_true', help='Подтвердить просмотр видео и проверку текста/звука')
    demo = commands.add_parser('demo', help='Собрать локальное демо монтажа с системной озвучкой')
    demo.add_argument('--output', type=Path, default=ROOT/'output')
    a = commands.add_parser('analyze', help='Проанализировать видеофайл или публичную ссылку Reels')
    a.add_argument('source', help='Путь к файлу или https://www.instagram.com/reel/ID/')
    a.add_argument('--output', type=Path, default=ROOT / 'output', help='Родительский каталог результатов')
    a.add_argument('--language', choices=['auto', 'ru', 'zh', 'en'], default='auto')
    a.add_argument('--model', choices=['tiny', 'base', 'small', 'medium', 'large-v3', 'turbo'], default='tiny')
    a.add_argument('--allow-model-download', action='store_true', help='Разрешить бесплатную загрузку выбранной модели, если её нет')
    a.add_argument('--threads', type=int, choices=range(1, 17), default=4)
    a.add_argument('--scene-threshold', type=fraction, default=.30)
    a.add_argument('--sample-every', type=positive, default=1., help='Интервал OCR-кадров после первых 3 секунд')
    a.add_argument('--max-frames', type=int, choices=range(12, 601), default=180, metavar='12..600')
    a.add_argument('--max-duration', type=positive, default=600.)
    a.add_argument('--topic', choices=['auto', *LESSONS], default='auto', help='Учебная тема сценария')
    a.add_argument('--lesson', type=Path, help='JSON собственной проверенной учебной карточки')
    a.add_argument('--skip-asr', action='store_true', help='Пропустить речь; это будет явно отмечено в отчёте')
    a.add_argument('--skip-ocr', action='store_true', help='Пропустить текст на кадрах; наличие субтитров останется неизвестным')
    return p


def doctor(tools):
    import whisper
    import yt_dlp
    print(f'Python: {sys.version.split()[0]} ({sys.executable})')
    for tool in ('ffmpeg', 'ffprobe'):
        print(run([tools.exe(tool), '-version']).stdout.splitlines()[0])
    for package in ('openai-whisper', 'yt-dlp', 'torch'):
        print(f'{package}: {version(package)}')
    print(f'RULES.md: {len(tools.rules)} символов; TOOLS.md: прочитан')
    print(f'Apple Vision OCR (сборка): {compile_ocr()}')
    print(f'Whisper tiny: {"найдена" if (Path.home()/".cache/whisper/tiny.pt").is_file() else "не найдена"}')
    print('Проверка завершена. Cookies и авторизация Instagram не используются.')
    return 0


def execute(args, tools):
    root = args.output.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    output = root / (now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:8])
    output.mkdir()
    print(f'Результаты: {output}', flush=True)
    (output / 'rules_snapshot.md').write_text(tools.rules, encoding='utf-8')
    (output / 'tools_snapshot.md').write_text(tools.documentation, encoding='utf-8')
    try:
        print('1/6 Получение исходника без авторизации…', flush=True)
        path, source = media.acquire(args.source, output, tools)
        print('2/6 Параметры, кандидаты на склейки и кадры…', flush=True)
        meta = media.probe(path, tools, args.max_duration)
        editing = media.scenes(path, output, tools, meta['duration'], args.scene_threshold)
        frames = media.frames(path, output, tools, meta['duration'], args.sample_every, args.max_frames)
        write_json(output / 'frames.json', frames)
        print('3/6 Распознавание речи с таймингами…', flush=True)
        audio_info = {'status': 'no_audio', 'quiet_intervals': [], 'quiet_ratio': None}
        if meta['has_audio']:
            wav, audio_info = media.audio(path, output, tools, meta['duration'])
            audio_info['status'] = 'measured'
        if args.skip_asr or not meta['has_audio'] or audio_info.get('quiet_ratio', 0) > .98:
            status = 'skipped' if args.skip_asr else ('no_audio' if not meta['has_audio'] else 'quiet_audio')
            speech = {'status': status, 'model': args.model, 'language': None, 'text': '', 'segments': []}
        else:
            speech = transcribe(wav, args.model, args.language, args.threads, args.allow_model_download)
        export_transcript(speech, output)
        print('4/6 Экранный текст и вероятные субтитры — Apple Vision…', flush=True)
        ocr = recognize(output, frames, args.skip_ocr)
        write_json(output / 'ocr.json', ocr)
        if ocr['status'] not in ('completed', 'skipped'):
            print(f'Внимание: OCR {ocr["status"]}. Ограничение будет записано в отчёт.', flush=True)
        print('5/6 Первые 3 секунды, структура, монтаж и сценарий…', flush=True)
        analysis = analyze(meta, editing, speech, ocr, audio_info)
        scenario = make_scenario(speech, analysis, tools.rules, args.topic, args.lesson)
        incomplete = ocr['status'] != 'completed' or speech['status'] == 'skipped'
        data = {'schema_version': 1, 'status': 'partial' if incomplete else 'completed', 'created_at': now.isoformat(), 'source': source,
                'authentication_used': False, 'media': meta, 'editing': editing, 'speech': speech,
                'frames': frames, 'ocr': {'status': ocr['status'], 'languages': ocr['languages'], 'error': ocr.get('error')},
                'analysis': analysis, 'scenario': scenario,
                'parameters': {'language': args.language, 'model': args.model, 'scene_threshold': args.scene_threshold,
                               'sample_every': args.sample_every, 'max_frames': args.max_frames,
                               'topic': args.topic, 'skip_asr': args.skip_asr, 'skip_ocr': args.skip_ocr},
                'versions': {p: version(p) for p in ('openai-whisper', 'yt-dlp', 'torch')}}
        write_json(output / 'analysis.json', data)
        write_json(output / 'scenario.json', scenario)
        print('6/6 Отчёт и файлы таймингов…', flush=True)
        render(data, output)
        print(f'Готово: {output / "report.html"}\nСценарий: {output / "scenario.md"}', flush=True)
        return 0
    except SourceRequired:
        raise
    except Exception as exc:
        write_json(output / 'error.json', {'status': 'failed', 'type': type(exc).__name__, 'message': str(exc)})
        raise


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        tools = Tools.load()
        # Whisper invokes ffmpeg by name; the launcher must work without shell activation.
        os.environ['PATH'] = tools.env()['PATH']
        if args.command == 'doctor':
            return doctor(tools)
        if args.command == 'edit':
            from .editor import prepare
            prepare(args.project, args.output, tools)
            return 0
        if args.command == 'export':
            from .editor import export
            export(args.job, tools, args.reviewed)
            return 0
        if args.command == 'demo':
            from .editing_demo import make_editing_demo
            from .editor import prepare
            project = make_editing_demo(args.output, tools)
            prepare(project, args.output, tools)
            return 0
        return execute(args, tools)
    except SourceRequired as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except (AnalysisError, ValueError, OSError, KeyError, TypeError, IndexError, RuntimeError, ImportError) as exc:
        print(f'Ошибка: {exc}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print('Анализ остановлен. Уже созданные файлы сохранены.', file=sys.stderr)
        return 130
