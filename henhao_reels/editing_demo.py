"""Original motion backgrounds and local macOS speech for an internal editing demo."""
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .common import run, write_json
from .editor import audio_length, ff
from .editor_style import load_style


def make_editing_demo(output, tools):
    style, _ = load_style(tools.rules)  # Read brand rules before creating every new Reel.
    folder = output.expanduser().resolve()/('demo-assets-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-')+uuid4().hex[:6])
    folder.mkdir(parents=True)
    phrases = [
        ('Milena', 'Как сказать привет по-китайски?'),
        ('Tingting', '你好。'),
        ('Milena', 'Это значит: привет.'),
        ('Milena', 'В пиньине тоны отмечают над гласными.'),
        ('Tingting', '你好。'),
        ('Milena', 'Повторите вслух и сохраните пример.')
    ]
    pieces, captions = [], []
    cursor = 0
    # Intentional long gaps demonstrate pause removal, without third-party stock recordings.
    for i, (voice, text) in enumerate(phrases):
        path = folder/f'speech-{i}.aiff'
        run(['/usr/bin/say', '-v', voice, '-r', '158', '-o', path, text])
        duration = audio_length(path, tools)
        pieces.append(path)
        words = text.split()
        weight = sum(len(w) for w in words)
        start = cursor
        timings = []
        for word in words:
            end = start+duration*len(word)/weight
            timings.append({'start': start, 'end': end, 'word': word})
            start = end
        captions.append({'start': cursor, 'end': cursor+duration, 'text': text,
                         'words': timings, 'timing': 'estimated'})
        cursor += duration+1.05
    args, graph = [], []
    for i, path in enumerate(pieces):
        args += ['-i', path]
        graph.append(f'[{i}:a]aresample=48000,aformat=sample_fmts=s16:channel_layouts=mono,apad=pad_dur=1.05[a{i}]')
    graph.append(''.join(f'[a{i}]' for i in range(len(pieces)))+f'concat=n={len(pieces)}:v=0:a=1[a]')
    ff(tools, args+['-filter_complex', ';'.join(graph), '-map', '[a]', '-ar', '48000', '-c:a', 'pcm_s16le', folder/'voice.wav'])
    p = style['palette']
    # Drawn from brand shapes; these are original procedural assets, not stock footage.
    for i, base in enumerate(('dark', 'muted', 'dark')):
        graph = (f'color=c={p[base]}:s=1080x1920:r=30:d={cursor:.3f},'
                 f'drawgrid=w=120:h=120:t=1:c={p["light"]}@0.07,'
                 f'drawbox=x=610:y=350:w=400:h=1100:c={p["accent"]}@0.10:t=fill,'
                 f'drawbox=x=120:y=560:w=120:h=650:c={p["light"]}@0.09:t=fill,'
                 f'drawbox=x=330:y=870:w=570:h=8:c={p["accent"]}:t=fill,'
                 f'rotate=0.008*sin(t*0.9+{i}):fillcolor={p[base]}')
        ff(tools, ['-f', 'lavfi', '-i', graph, '-an', '-c:v', 'libx264', '-preset', 'ultrafast',
                   '-crf', '20', '-threads', str(style['export']['threads']), '-pix_fmt', 'yuv420p', folder/f'background-{i}.mp4'])
    rights = {'source': 'Оригинальная процедурная графика henhao_reels/editing_demo.py',
              'permission': 'Создано внутри проекта из геометрических фигур; сторонних материалов нет.'}
    voice_rights = {'source': 'Локальные системные голоса macOS Milena и Tingting; без загрузки голосов',
                    'permission': 'Только внутреннее техническое демо. Для публикации заменить записью преподавателя с разрешением.'}
    project = {'version': 1, 'mode': 'voiceover', 'remove_pauses': True,
               'videos': [{'path': f'background-{i}.mp4', 'rights': rights} for i in range(3)],
               'voiceover': {'path': 'voice.wav', 'rights': voice_rights}, 'captions': captions,
               'titles': [
                   {'start': captions[0]['start'], 'end': captions[1]['end'], 'text': 'Одно слово.\nПервый диалог.'},
                   {'start': captions[2]['start'], 'end': captions[3]['end'], 'text': 'Смотрите на тоны'},
                   {'start': captions[4]['start'], 'end': captions[5]['end'], 'text': 'Теперь ваша очередь'}
               ],
               'cards': [{'start': captions[1]['start'], 'end': captions[3]['end'], 'hanzi': '你好', 'pinyin': 'nǐ hǎo', 'translation': 'Привет'},
                         {'start': captions[4]['start'], 'end': captions[5]['end'], 'hanzi': '你好', 'pinyin': 'nǐ hǎo', 'translation': 'Привет'}]}
    write_json(folder/'project.json', project)
    print(f'Демопроект: {folder/"project.json"}', flush=True)
    return folder/'project.json'
