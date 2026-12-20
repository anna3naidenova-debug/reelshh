#!/usr/bin/env python3
"""Generate an offline eight-second fixture with known cuts and multilingual text."""
import argparse
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from henhao_reels.common import Tools, run


def filter_path(path):
    # FFmpeg filtergraph quoting, independent of shell quoting.
    return str(path).replace('\\', '\\\\').replace(':', '\\:').replace("'", "'\\''")


def make_demo(target, speech=None):
    tools = Tools.load()
    target = target.expanduser().resolve()
    if target.exists():
        raise ValueError(f'Файл уже существует: {target}; выберите новое имя.')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='henhao-demo-') as temporary:
        text = Path(temporary) / 'text.txt'
        text.write_text('Говорите медленнее\n请慢点说。\nQǐng màn diǎn shuō.', encoding='utf-8')
        args = [tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-loglevel', 'error']
        for color in ('black', 'white', 'black', 'white'):
            args += ['-f', 'lavfi', '-i', f'color={color}:s=540x960:r=30:d=2']
        args += ['-i', str(speech)] if speech else ['-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono']
        font = '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'
        graph = ("[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0,"
                 f"drawtext=fontfile='{filter_path(font)}':textfile='{filter_path(text)}':"
                 'fontsize=36:fontcolor=white:box=1:boxcolor=black:x=(w-tw)/2:y=h*0.60[v]')
        args += ['-filter_complex', graph, '-map', '[v]', '-map', '4:a:0', '-t', '8',
                 '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                 '-c:a', 'aac', '-ar', '48000', '-movflags', '+faststart', target]
        run(args)
    return target


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=Path('output/demo.mp4'))
    p.add_argument('--speech', type=Path, help='Необязательная локальная запись речи для теста Whisper')
    a = p.parse_args()
    print(make_demo(a.output, a.speech))
