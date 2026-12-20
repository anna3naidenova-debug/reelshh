from html import escape
import re

from .common import timestamp


def table(headers, rows):
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', '<br>')
    return '\n'.join(['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join('---' for _ in headers) + ' |',
                      *['| ' + ' | '.join(cell(v) for v in row) + ' |' for row in rows]])


def html_fragment(markdown):
    """Render the small, controlled Markdown subset used by this report, escaping source text."""
    result, in_table, in_list = [], False, False
    for line in markdown.splitlines():
        is_table, is_list = line.startswith('| '), line.startswith('- ')
        if in_table and not is_table:
            result.append('</table></div>')
            in_table = False
        if in_list and not is_list:
            result.append('</ul>')
            in_list = False
        if is_table:
            if not in_table:
                result.append('<div class="scroll"><table>')
                in_table = True
            cells = re.split(r'(?<!\\)\|', line.strip().strip('|'))
            if all(re.fullmatch(r'\s*:?-+:?\s*', c) for c in cells):
                continue
            result.append('<tr>' + ''.join('<td>' + escape(c.strip().replace('\\|', '|')).replace('&lt;br&gt;', '<br>')
                                          + '</td>' for c in cells) + '</tr>')
        elif is_list:
            if not in_list:
                result.append('<ul>')
                in_list = True
            result.append('<li>' + escape(line[2:]) + '</li>')
        elif line.startswith('#'):
            level = min(3, len(line) - len(line.lstrip('#')))
            result.append(f'<h{level}>' + escape(line.lstrip('# ')) + f'</h{level}>')
        elif line.strip():
            result.append('<p>' + escape(line) + '</p>')
    if in_table:
        result.append('</table></div>')
    rendered = ''.join(result)
    if in_list:
        rendered += '</ul>'
    return rendered


def scenario_markdown(scenario):
    rows = [(f'{s["start"]}–{s["end"]} с', s['role'], s['voice'], s['screen'], s['edit']) for s in scenario['shots']]
    return (f'# Сценарий HĚN HĂO: {scenario["title"]}\n\n'
            f'Статус: редакторский черновик, локальные шаблоны. {scenario["selection_basis"]}\n\n'
            f'{scenario["format"]}. Целевая длительность черновика — 30 с. Палитра: {", ".join(scenario["palette"])}.\n\n'
            f'Приём исходника: {scenario["source_inspiration"]["hook_hypothesis"]} (гипотеза).\n\n'
            + table(['Время', 'Задача', 'Речь', 'Текст на экране', 'Монтаж'], rows)
            + '\n\n' + scenario['pace_note'] + '\n\nПеред съёмкой:\n\n'
            + '\n'.join('- ' + item for item in scenario['review']) + '\n')


def render(data, output):
    meta, editing, speech, analysis, scenario = [data[k] for k in ('media', 'editing', 'speech', 'analysis', 'scenario')]
    hook = analysis['hook']
    md = [f'# Анализ Reels для HĚN HĂO\n\nДата: {data["created_at"]}. Статус: {data["status"]}. '
          f'Источник: {data["source"].get("url", data["source"].get("file", ""))}.',
          '## Измеренные параметры\n\n' + table(['Показатель', 'Значение'], [
              ('Длительность', f'{meta["duration"]:.2f} с'), ('Кадр', f'{meta["width"]}×{meta["height"]}'),
              ('FPS', f'{meta["fps"]:.3f}'), ('Кандидаты на склейки', len(editing['cuts'])),
              ('Средняя длительность плана', f'{editing["mean_shot_duration"]:.2f} с'),
              ('Склеек в минуту', f'{editing["cuts_per_minute"]:.1f}'),
              ('Распознавание речи', speech['status']), ('Язык Whisper', speech.get('language', '—')),
              ('OCR', analysis['subtitles']['ocr_status'])]),
          f'## Первые три секунды\n\nРечь: {hook["speech"] or "не распознана"}\n\n'
          f'Текст в кадре: {" / ".join(hook["onscreen_text"]) or "не распознан"}\n\n'
          f'Гипотеза о хуке: **{hook["type_hypothesis"]}**. '
          f'Кандидатов на склейки: {len(hook["cuts"])}.\n\n'
          'Оценка относится к тексту и измеренным склейкам; визуальный смысл вступления оцените по кадрам ниже.',
          '## Субтитры и экранный текст\n\n' + analysis['subtitles']['verdict'] + '\n\n'
          + f'Выборка: {analysis["subtitles"]["sampled_frames"]} кадров. '
          + f'Встроенные дорожки субтитров: {", ".join(meta["subtitle_tracks"]) or "не найдены"}. '
          + 'Вшитые надписи проверяются отдельно через OCR. Доля совпадений на выборке не является покрытием всего видео.\n\n'
          + table(['Время', 'OCR-текст', 'Вероятный субтитр', 'Зона интерфейса'], [
              (timestamp(e['time']), e['text'], 'возможно' if e['likely_subtitle'] else 'не подтверждено',
               'проверить' if e['safe_area_risk'] else 'без риска по ориентиру') for e in analysis['subtitles']['events'][:100]]),
          '## Структура по текстовым признакам\n\n' + table(['От', 'До', 'Роль — гипотеза', 'Речь'], [
              (timestamp(s['start']), timestamp(s['end']), s['role'], s['evidence']) for s in analysis['structure']]),
          '## Монтаж\n\n' + table(['От', 'До', 'План, с'], [
              (timestamp(s['start']), timestamp(s['end']), f'{s["duration"]:.2f}') for s in editing['shots']])
          + '\n\nСклейки внутри слова — кандидаты для прослушивания: '
          + (', '.join(f'{c["time"]:.2f} с ({c["word"]})' for c in analysis['cut_inside_word_candidates']) or 'не найдены')
          + '. Музыкальный ритм и плавность переходов автоматически не оценивались.',
          '## Звук и паузы\n\nНизкая громкость измеряется по уровню −35 dB, от 0,4 с. '
          'Это не детектор отсутствия речи: музыка и шум влияют на результат.\n\n'
          + table(['От', 'До', 'Интервал, с'], [(timestamp(s['start']), timestamp(s['end']),
                    f'{s["end"]-s["start"]:.2f}') for s in analysis['audio'].get('quiet_intervals', [])]),
          '## Рекомендации для адаптации\n\n' + '\n'.join('- ' + s for s in analysis['recommendations'])
          + '\n- Проверить субтитры, иероглифы и пиньинь по сохранённой копии RULES.md.',
          '## Ограничения анализа\n\n' + '\n'.join('- ' + s for s in analysis['limitations']),
          '## Файлы\n\n[Транскрипт с таймингами](transcript.srt) · [Слова и уверенность](transcript.json) · '
          '[Сценарий](scenario.md) · [Полные данные](analysis.json) · [Правила на момент анализа](rules_snapshot.md)']
    (output / 'report.md').write_text('\n\n'.join(md) + '\n', encoding='utf-8')
    (output / 'scenario.md').write_text(scenario_markdown(scenario), encoding='utf-8')
    # Escape all source text; report is static and has no script execution.
    cards = ''.join(f'<figure><img loading="lazy" src="{escape(f["file"], quote=True)}" alt="Кадр {f["time"]:.2f} с">'
                    f'<figcaption>{f["time"]:.2f} с</figcaption></figure>' for f in data['frames'])
    speech_rows = ''.join(f'<tr><td>{timestamp(s["start"])}</td><td>{timestamp(s["end"])}</td>'
                          f'<td>{escape(s["text"])}</td></tr>' for s in speech['segments'])
    html = f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HĚN HĂO — анализ Reels</title><style>
body{{background:#DDDFD9;color:#0D141C;font:17px/1.6 system-ui,sans-serif;max-width:1180px;margin:auto;padding:28px}}
h1,h2{{line-height:1.2}}h1{{border-left:6px solid #FF3C00;padding-left:16px}}a{{color:#0D141C}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px}}figure{{margin:0}}img{{width:100%;height:auto}}
figcaption{{color:#394747}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;background:#f8f8f5;padding:20px;border-radius:8px}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #889494;padding:8px;text-align:left;vertical-align:top}}nav{{margin:20px 0}}.scroll{{overflow-x:auto;margin:18px 0}}section{{background:#f8f8f5;padding:20px;margin:20px 0;border-radius:8px}}</style>
<h1>HĚN HĂO — анализ Reels</h1><nav><a href="report.md">Отчёт Markdown</a> · <a href="scenario.md">Сценарий</a> ·
<a href="transcript.srt">SRT</a> · <a href="analysis.json">JSON</a></nav>
<section>{html_fragment(chr(10).join(md)[len('# Анализ Reels для HĚN HĂO'):])}</section><h2>Кадры с таймингами</h2><div class="grid">{cards}</div>
<h2>Распознанная речь</h2><table><tr><th>От</th><th>До</th><th>Текст</th></tr>{speech_rows}</table>
<section>{html_fragment(scenario_markdown(scenario))}</section></html>'''
    (output / 'report.html').write_text(html, encoding='utf-8')
