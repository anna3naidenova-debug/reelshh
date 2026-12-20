"""Native libass typography, word highlights and vector motion graphics."""
from .common import AnalysisError
from .editor_style import wrap


def color(hex_color, alpha=0):
    r, g, b = hex_color.lstrip('#')[0:2], hex_color[3:5], hex_color[5:7]
    return f'&H{alpha:02X}{b}{g}{r}&'


def timecode(t):
    cs = max(0, round(t*100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f'{h}:{m:02}:{s:02}.{cs:02}'


def literal(text):
    # Data may not inject ASS overrides, drawings, positions or new events.
    return text.replace('\\', '／').replace('{', '(').replace('}', ')').replace('\r', ' ').replace('\n', ' ')


def build_ass(plan, style, font):
    f, p, ty, lo, safe, anim = (style[k] for k in ('frame', 'palette', 'type', 'layout', 'safe', 'animation'))
    width = f['width']-safe['left']-safe['right']
    x, inner = safe['left'], width-2*lo['padding']
    center = x+width/2
    duration = plan['duration']
    rows = [f'''[Script Info]
ScriptType: v4.00+
PlayResX: {f['width']}
PlayResY: {f['height']}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{style['font']['family']},{ty['subtitle']},{color(p['light'])},{color(p['light'])},{color(p['dark'])},{color(p['dark'])},0,0,0,0,100,100,0,0,1,{ty['outline']},0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text''']
    events = []

    def event(a, b, text, layer=2):
        if b > a:
            rows.append(f'Dialogue: {layer},{timecode(a)},{timecode(b)},Main,,0,0,0,,{text}')

    def rect(a, b, y, height, fill, opacity=1, left=x, w=width, layer=0, motion=''):
        alpha = round((1-opacity)*255)
        event(a, b, f'{{\\an7\\pos({left},{y})\\bord0\\shad0\\1c{color(fill)}\\1a&H{alpha:02X}&{motion}\\p1}}m 0 0 l {w} 0 l {w} {height} l 0 {height}{{\\p0}}', layer)

    def text(a, b, value, size, y, fill=None, move=False, max_lines=2, centered=False):
        font.check(value)
        lines = [line for paragraph in value.splitlines() for line in wrap(literal(paragraph), font, size, inner, max_lines)]
        if len(lines) > max_lines:
            raise AnalysisError(f'Текст длиннее {max_lines} строк: {value!r}. Разделите надпись.')
        line_h = size*lo['line_height']
        if y < safe['top'] or y+len(lines)*line_h > f['height']-safe['bottom']:
            raise AnalysisError(f'Текст выходит из безопасной зоны: {value}')
        for i, line in enumerate(lines):
            yy = y+i*line_h
            xx = center if centered else x+lo['padding']
            align = 8 if centered else 7
            pos = f'\\move({xx},{yy+anim["title_slide_px"]},{xx},{yy},0,{anim["enter_ms"]})' if move else f'\\pos({xx},{yy})'
            event(a, b, f'{{\\an{align}{pos}\\fs{size}\\1c{color(fill or p["light"])}\\fad({anim["enter_ms"]},{anim["exit_ms"]})}}{line}')
        return lines

    text(0, duration, style['brand'], ty['brand'], lo['brand_y'])
    rect(0, duration, lo['brand_y']+ty['brand']*lo['line_height']+lo['brand_line_gap'],
         anim['progress_height'], p['muted'])
    rect(0, duration, lo['brand_y']+ty['brand']*lo['line_height']+lo['brand_line_gap'],
         anim['progress_height'], p['accent'], layer=1,
         motion=f'\\fscx0\\t(0,{round(duration*1000)},\\fscx100)')
    for title in plan['titles']:
        rect(title['start'], title['end'], lo['title_y']-lo['padding'], lo['title_height'], p['dark'], anim['panel_opacity'])
        text(title['start'], title['end'], title['text'], ty['title'], lo['title_y'], move=True)
    for card in plan['cards']:
        a, b = card['start'], card['end']
        rect(a, b, lo['card_y'], lo['card_height'], p['dark'], anim['panel_opacity'])
        rect(a, b, lo['card_y'], lo['card_rule_height'], p['accent'])
        text(a, b, card['hanzi'], ty['hanzi'], lo['card_hanzi_y'], p['light'], centered=True, max_lines=1)
        text(a, b, card['pinyin'], ty['pinyin'], lo['card_pinyin_y'], p['accent'], centered=True, max_lines=1)
        text(a, b, card['translation'], ty['translation'], lo['card_translation_y'], centered=True, max_lines=1)
    for cap in plan['captions']:
        a, b = cap['start'], cap['end']
        rect(a, b, lo['subtitle_y']-lo['padding'], lo['subtitle_height'], p['dark'], anim['panel_opacity'])
        lines = text(a, b, cap['text'], ty['subtitle'], lo['subtitle_y'])
        # Highlight only when token sequence matches. Uncertain timing is labelled in the review.
        tokens = [literal(w['word']).strip() for w in cap.get('words', [])]
        visual_tokens = [v for line in lines for v in line.split()]
        if tokens and tokens == visual_tokens:
            idx = 0
            for li, line in enumerate(lines):
                line_words = line.split()
                for wi, token in enumerate(line_words):
                    word = cap['words'][idx]
                    yy = lo['subtitle_y']+li*ty['subtitle']*lo['line_height']
                    # Re-render the complete line with an inline color override. The shaper
                    # computes the same glyph positions; no guessed per-word pixel offsets.
                    highlighted = ' '.join((f'{{\\1c{color(p["accent"])}}}'+v+f'{{\\1c{color(p["light"])}}}')
                                           if j == wi else v for j, v in enumerate(line_words))
                    event(max(a, word['start']), min(b, word['end']),
                          f'{{\\an7\\pos({x+lo["padding"]},{yy:.2f})\\fs{ty["subtitle"]}}}{highlighted}', 3)
                    idx += 1
        events.append({'start': a, 'end': b, 'lines': lines})
    return '\n'.join(rows)+'\n', events
