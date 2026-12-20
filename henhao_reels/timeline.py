"""Frame-aligned pause removal and one mapping shared by video, audio and text."""
import math
import re

from .common import AnalysisError, run


def silence_intervals(path, duration, tools, style):
    cfg = style['silence']
    result = run([tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-i', path,
                  '-vn', '-af', f"silencedetect=n={cfg['threshold_db']}dB:d={cfg['minimum_seconds']}",
                  '-f', 'null', '-'])
    start, spans = None, []
    for line in result.stderr.splitlines():
        m = re.search(r'silence_start: ([\d.eE+-]+)', line)
        if m:
            start = max(0., float(m[1]))
        m = re.search(r'silence_end: ([\d.eE+-]+)', line)
        if m and start is not None:
            spans.append([start, min(duration, float(m[1]))])
            start = None
    if start is not None:
        spans.append([start, duration])
    return spans


def merge(spans):
    result = []
    for a, b in sorted(spans):
        if b <= a:
            continue
        if result and a <= result[-1][1]:
            result[-1][1] = max(b, result[-1][1])
        else:
            result.append([a, b])
    return result


def keep_intervals(duration, quiet, protected, style, remove=True):
    fps = style['frame']['fps']
    frames = math.floor(duration * fps + 1e-6)
    cfg = style['silence']
    guard = cfg['word_guard_seconds']
    protected = merge([[max(0, a-guard), min(duration, b+guard)] for a, b in protected])
    removals = []
    if remove:
        for a, b in quiet:
            # At the outer edges keep only the margin next to speech, not an
            # orphan silent fragment at the beginning/end of the finished reel.
            a, b = (0 if a <= 1/fps else a+cfg['keep_seconds']/2,
                    duration if b >= duration-1/fps else b-cfg['keep_seconds']/2)
            candidates = [[a, b]] if b > a else []
            for x, y in protected:
                candidates = [p for c, d in candidates for p in
                              ([[c, min(d, x)]] if c < x else []) + ([[max(c, y), d]] if y < d else [])
                              if p[1] > p[0]]
            for c, d in candidates:
                # Round inward: never eat the protected boundaries of a word.
                left, right = math.ceil(c*fps-1e-7), math.floor(d*fps+1e-7)
                if right-left >= math.ceil(cfg['minimum_clip_seconds']*fps):
                    removals.append([max(0, left), min(frames, right)])
    removals = merge(removals)
    spans, cursor, out = [], 0, 0
    for a, b in removals + [[frames, frames]]:
        if a > cursor:
            spans.append({'source_start': cursor/fps, 'source_end': a/fps,
                          'start': out/fps, 'end': (out+a-cursor)/fps, 'frames': a-cursor})
            out += a-cursor
        cursor = max(cursor, b)
    if out < fps * .2:
        raise AnalysisError('После сокращения пауз осталось меньше 0.2 с. Проверьте дорожку.')
    return spans


def map_time(value, spans):
    for span in spans:
        if value <= span['source_start']:
            return span['start']
        if value <= span['source_end']:
            return span['start'] + value-span['source_start']
    return spans[-1]['end']


def map_captions(captions, spans):
    mapped = []
    for c in captions:
        item = dict(c, start=map_time(c['start'], spans), end=map_time(c['end'], spans))
        item['words'] = [dict(w, start=map_time(w['start'], spans), end=map_time(w['end'], spans))
                         for w in c.get('words', [])]
        if item['end']-item['start'] > .01:
            mapped.append(item)
    return mapped
