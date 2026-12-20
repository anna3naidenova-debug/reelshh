import json
from pathlib import Path

from .common import ROOT, AnalysisError, run


def compile_ocr():
    source = ROOT / 'tools/vision_ocr.swift'
    cache = ROOT / '.cache'
    cache.mkdir(exist_ok=True)
    binary = cache / 'vision_ocr'
    if not binary.exists() or binary.stat().st_mtime < source.stat().st_mtime:
        run(['/usr/bin/swiftc', '-O', '-module-cache-path', cache / 'swift-modules',
             '-framework', 'Vision', '-framework', 'ImageIO', source, '-o', binary], timeout=180)
    return binary


def recognize(output, frames, skip=False):
    if skip:
        return {'status': 'skipped', 'engine': None, 'languages': [],
                'frames': [{**f, 'lines': []} for f in frames]}
    try:
        binary = compile_ocr()
        run([binary, output / 'frames.json', output / 'ocr.json'], timeout=max(120, len(frames) * 15))
        result = json.loads((output / 'ocr.json').read_text())
        errors = sum(bool(f.get('error')) for f in result['frames'])
        result['status'] = 'completed' if errors == 0 else ('failed' if errors == len(frames) else 'partial')
        if errors:
            result['error'] = '; '.join(sorted(set(f['error'] for f in result['frames'] if f.get('error'))))
        return result
    except AnalysisError as exc:
        return {'status': 'unavailable', 'engine': None, 'languages': [], 'error': str(exc),
                'frames': [{**f, 'lines': []} for f in frames]}
