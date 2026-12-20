"""RULES.md style and a dependency-free TrueType glyph/advance check."""
import json
import math
from pathlib import Path
import re
import struct

from .common import AnalysisError


class Font:
    def __init__(self, path):
        self.data = Path(path).read_bytes()
        d = self.data
        if d[:4] not in (b'\x00\x01\x00\x00', b'true'):
            raise AnalysisError('Для проверки глифов нужен отдельный TrueType TTF, не TTC/OTF.')
        self.tables = {}
        for i in range(self.u16(4)):
            tag, _, offset, length = struct.unpack_from('>4sIII', d, 12 + i * 16)
            self.tables[tag.decode()] = (offset, length)
        self.units = self.u16(self.tables['head'][0] + 18)
        count = self.u16(self.tables['hhea'][0] + 34)
        base = self.tables['hmtx'][0]
        self.advances = [self.u16(base + i * 4) for i in range(count)]
        base = self.tables['cmap'][0]
        self.cmaps = []
        for i in range(self.u16(base + 2)):
            platform, encoding, offset = struct.unpack_from('>HHI', d, base + 4 + 8 * i)
            sub = base + offset
            if (platform == 0 or (platform == 3 and encoding in (1, 10))) and self.u16(sub) in (4, 12):
                self.cmaps.append(sub)

    def u16(self, offset):
        return struct.unpack_from('>H', self.data, offset)[0]

    def glyph(self, ch):
        code = ord(ch)
        for base in self.cmaps:
            if self.u16(base) == 12:
                count = struct.unpack_from('>I', self.data, base + 12)[0]
                for i in range(count):
                    a, b, gid = struct.unpack_from('>III', self.data, base + 16 + i * 12)
                    if a <= code <= b:
                        return gid + code - a
            elif code <= 65535:
                n = self.u16(base + 6) // 2
                for i in range(n):
                    end = self.u16(base + 14 + i * 2)
                    start = self.u16(base + 16 + n * 2 + i * 2)
                    if start <= code <= end:
                        delta = self.u16(base + 16 + n * 4 + i * 2)
                        loc = base + 16 + n * 6 + i * 2
                        offset = self.u16(loc)
                        if not offset:
                            return (code + delta) & 65535
                        gid = self.u16(loc + offset + 2 * (code - start))
                        return (gid + delta) & 65535 if gid else 0
        return 0

    def check(self, text):
        missing = sorted({c for c in text if not c.isspace() and not self.glyph(c)})
        if missing:
            raise AnalysisError('Шрифт не содержит глифы: ' + ''.join(missing))

    def width(self, text, size):
        # A small reserve covers shaping/kerning differences in libass.
        return sum(self.advances[min(self.glyph(c), len(self.advances)-1)] for c in text) * size / self.units * 1.04


def load_style(rules):
    match = re.search(r'<!-- henhao-editor-style:start -->\s*```json\s*(.*?)\s*```\s*<!-- henhao-editor-style:end -->', rules, re.S)
    if not match:
        raise AnalysisError('В RULES.md отсутствует блок henhao-editor-style.')
    style = json.loads(match[1])
    if style['frame'] != {'width': 1080, 'height': 1920, 'fps': 30}:
        raise AnalysisError('RULES.md: финальный формат должен быть 1080 × 1920, 30 FPS.')
    if not all(re.fullmatch(r'#[0-9A-Fa-f]{6}', c) for c in style['palette'].values()):
        raise AnalysisError('Цвета должны быть в формате #RRGGBB.')
    if style['animation']['transition'] not in ('cut', 'dip'):
        raise AnalysisError('Переход: cut или dip.')
    if not 0 <= style['animation']['panel_opacity'] <= 1:
        raise AnalysisError('Неверная прозрачность подложки.')
    silence = style['silence']
    if not 0 <= silence['keep_seconds'] < silence['minimum_seconds'] or silence['word_guard_seconds'] < 0:
        raise AnalysisError('Некорректные настройки сокращения пауз.')
    if style['captions']['max_lines'] != 2 or style['captions']['max_words'] < 1:
        raise AnalysisError('Субтитры: 2 строки максимум, положительное число слов.')
    if style['export']['preview_width'] % 2 or not 100 <= style['export']['preview_width'] <= 1080:
        raise AnalysisError('Некорректная ширина предпросмотра.')
    def check_numbers(obj):
        for value in obj.values():
            if isinstance(value, dict):
                check_numbers(value)
            elif isinstance(value, (int, float)) and not math.isfinite(value):
                raise AnalysisError('Настройки RULES.md должны содержать конечные числа.')
    check_numbers(style)
    if not 1 <= style['export']['threads'] <= 16 or not -30 <= style['audio']['lufs'] <= -5:
        raise AnalysisError('Некорректные threads или целевая громкость.')
    if style['audio']['sample_rate'] != 48000:
        raise AnalysisError('Для экспорта HĚN HĂO требуется звук 48 кГц.')
    if style['layout']['video_fit'] not in ('cover', 'contain'):
        raise AnalysisError('layout.video_fit: cover или contain.')
    if any(v < 0 for v in style['safe'].values()):
        raise AnalysisError('Безопасные отступы должны быть неотрицательными.')
    width = 1080-style['safe']['left']-style['safe']['right']-2*style['layout']['padding']
    if width <= 0 or any(v <= 0 for v in style['type'].values()):
        raise AnalysisError('Неверные размеры текста или безопасной зоны.')
    layout = style['layout']
    for top, height in ((layout['title_y']-layout['padding'], layout['title_height']),
                        (layout['subtitle_y']-layout['padding'], layout['subtitle_height']),
                        (layout['card_y'], layout['card_height'])):
        if top < style['safe']['top'] or top+height > 1920-style['safe']['bottom']:
            raise AnalysisError('Плашка выходит из безопасной зоны RULES.md.')
    if style['animation']['transition_seconds'] < 0 or style['audio']['generated_sfx_seconds'] <= 0:
        raise AnalysisError('Длительность эффекта должна быть положительной.')
    font = Font(style['font']['file'])
    font.check(style['font']['probe'] + style['brand'])
    return style, font


def wrap(text, font, size, width, max_lines=2):
    """Wrap Russian by words, CJK at glyph boundaries; never shrink text silently."""
    tokens = re.findall(r'[\u3400-\u9fff]|[^\s\u3400-\u9fff]+|\s+', text.strip())
    lines, line = [], ''
    for token in tokens:
        candidate = line + token
        if font.width(candidate.rstrip(), size) > width:
            if not line.strip() or font.width(token.strip(), size) > width:
                raise AnalysisError(f'Текст не помещается: {text!r}. Разделите реплику/заголовок.')
            lines.append(line.strip())
            line = token.lstrip()
        else:
            line = candidate
    if line.strip():
        lines.append(line.strip())
    if len(lines) > max_lines:
        raise AnalysisError(f'Текст длиннее {max_lines} строк: {text!r}. Разделите на карточки.')
    return lines
