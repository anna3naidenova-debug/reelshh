from difflib import SequenceMatcher
import re
import unicodedata


def normalized(text):
    text = ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c))
    return ''.join(re.findall(r'[\w]', text, re.UNICODE))


def similarity(text, speech):
    a, b = normalized(text), normalized(speech)
    if len(a) < 3 or not b:
        return 0.
    if a in b:
        return 1.
    words = re.findall(r'[a-zа-яё]{2,}', text.casefold())
    if len(words) >= 2:
        return sum(normalized(w) in b for w in words) / len(words)
    return SequenceMatcher(None, a, b).ratio()


def structural_units(segments):
    units = []
    for segment in segments:
        words = segment.get('words', [])
        if not words:
            units.append(segment)
            continue
        group = []
        for word in words:
            if group and group[0]['start'] < 3 <= word['start']:
                units.append({'start': group[0]['start'], 'end': group[-1]['end'],
                              'text': ''.join(w['word'] for w in group).strip()})
                group = []
            group.append(word)
            if re.search(r'[.!?。！？]\s*$', word['word']) or word['end'] - group[0]['start'] >= 5:
                units.append({'start': group[0]['start'], 'end': group[-1]['end'],
                              'text': ''.join(w['word'] for w in group).strip()})
                group = []
        if group:
            units.append({'start': group[0]['start'], 'end': group[-1]['end'],
                          'text': ''.join(w['word'] for w in group).strip()})
    return units


def analyze(meta, editing, speech, ocr, audio_info):
    duration = meta['duration']
    segments = speech['segments']
    hook_segments = [s for s in segments if s['start'] < 3 and s['end'] > 0]
    hook_words = [w['word'] for s in hook_segments for w in s.get('words', []) if w['start'] < 3]
    hook_text = ''.join(hook_words).strip() if hook_words else ' '.join(s['text'] for s in hook_segments)
    hook_lines = [l['text'] for f in ocr['frames'] if f['time'] < 3 for l in f['lines']]
    hook_lines = list(dict.fromkeys(hook_lines))
    combined_hook = hook_text + ' ' + ' '.join(hook_lines)
    if '?' in combined_hook or '？' in combined_hook or re.search(r'\b(как|почему|зачем|how|why)\b', combined_hook, re.I):
        hook_type = 'вопрос'
    elif re.search(r'ошиб|не говор|не делай|wrong|mistake|不要', combined_hook, re.I):
        hook_type = 'ошибка / предупреждение'
    elif re.search(r'\d|способ|фраз|науч|покаж|learn|方法', combined_hook, re.I):
        hook_type = 'конкретная польза / обещание'
    else:
        hook_type = 'тип не определён по распознанному тексту'
    word_starts = [w['start'] for s in segments for w in s.get('words', [])]
    first_speech = min(word_starts) if word_starts else min((s['start'] for s in segments), default=None)
    findings = []
    if abs(meta['width']/meta['height'] - 9/16) > .015:
        findings.append('Исходник отличается от 9:16; при адаптации потребуется продумать кадрирование.')
    if abs(meta['fps'] - 30) > .1:
        findings.append(f'Исходник {meta["fps"]:.2f} FPS; целевой экспорт HĚN HĂO — 30 FPS.')
    if first_speech is not None and first_speech > 1.5:
        findings.append(f'Первая распознанная речь начинается на {first_speech:.2f} с. Проверьте, достаточен ли визуальный хук до неё.')
    if editing['mean_shot_duration'] < 1:
        findings.append('Средний план короче секунды: учебному примеру может не хватать времени для чтения.')
    if not editing['cuts']:
        findings.append('Резкие смены кадров не обнаружены. Это не исключает зум, плавные переходы и движение внутри кадра.')

    events = []
    for frame in ocr['frames']:
        nearby = ' '.join(s['text'] for s in segments if s['start'] <= frame['time'] + 1 and s['end'] >= frame['time'] - 1)
        for line in frame['lines']:
            box = line['box']
            match = similarity(line['text'], nearby)
            # Geometry is measured, not a font-size or contrast measurement.
            event = {'time': frame['time'], 'frame': frame['file'], **line,
                     'speech_match': round(match, 3), 'likely_subtitle': match >= .45 and line['confidence'] >= .35,
                     'safe_area_risk': box['x'] < 80/1080 or box['x']+box['width'] > 920/1080
                     or box['y'] < 200/1920 or box['y']+box['height'] > 1560/1920,
                     'height_at_1920': round(box['height'] * 1920, 1)}
            events.append(event)
    likely = [e for e in events if e['likely_subtitle']]
    sample_count = len(ocr['frames'])
    if ocr['status'] != 'completed':
        subtitle_verdict = 'OCR не выполнен полностью; наличие вшитых субтитров не установлено.'
    elif likely:
        subtitle_verdict = 'Найдены надписи, похожие на субтитры по совпадению с речью; требуется визуальная проверка.'
    elif events:
        subtitle_verdict = 'Экранный текст найден; совпадение с речью недостаточно для подтверждения субтитров.'
    else:
        subtitle_verdict = 'На выбранных кадрах текст не распознан. Это не доказывает отсутствие субтитров.'
    risky = [e for e in events if e['safe_area_risk']]
    if risky:
        findings.append(f'На {len(set(e["frame"] for e in risky))} кадрах текст попадает в ориентировочную зону интерфейса Reels.')
    tiny_text = [e for e in likely if e['height_at_1920'] < 28]
    if tiny_text:
        findings.append('Часть вероятных субтитров имеет небольшую высоту букв; проверьте читаемость на телефоне.')
    if segments and not likely:
        findings.append('Для адаптации подготовьте проверенные русские субтитры; автоматический анализ не подтвердил их наличие в исходнике.')
    if any(s.get('needs_review') for s in segments):
        findings.append('Whisper пометил фрагменты с низкой уверенностью: сверить с аудио, особенно китайские слова и тоны.')
    markers = []
    for segment in structural_units(segments):
        text = segment['text']
        if re.search(r'сохран|подпиш|напиш|коммент|ссылк|save|follow|subscribe|关注', text, re.I):
            role = 'возможный призыв к действию'
        elif re.search(r'например|пример|допустим|example|比如', text, re.I):
            role = 'пример'
        elif segment['start'] < 3:
            role = 'хук / вступление'
        else:
            role = 'основная часть (роль требует редакторской проверки)'
        markers.append({'start': segment['start'], 'end': segment['end'], 'role': role, 'evidence': text})
    word_cuts = []
    for cut in editing['cuts']:
        for segment in segments:
            for word in segment.get('words', []):
                if word['start'] + .04 < cut['time'] < word['end'] - .04:
                    word_cuts.append({'time': cut['time'], 'word': word['word'].strip()})
    return {
        'editing_summary': {'mean_shot_duration': editing['mean_shot_duration'], 'cut_count': len(editing['cuts'])},
        'hook': {'window': [0, min(3., duration)], 'speech': hook_text,
                 'onscreen_text': hook_lines, 'type_hypothesis': hook_type,
                 'first_speech': first_speech, 'cuts': [c for c in editing['cuts'] if c['time'] < 3]},
        'subtitles': {'verdict': subtitle_verdict, 'ocr_status': ocr['status'],
                      'sampled_frames': sample_count, 'text_observations': len(events),
                      'probable_subtitle_observations': len(likely),
                      'sampled_frame_match_ratio': len(set(e['frame'] for e in likely)) / sample_count if sample_count else 0,
                      'events': events, 'embedded_tracks': meta['subtitle_tracks']},
        'structure': markers, 'cut_inside_word_candidates': word_cuts, 'audio': audio_info,
        'recommendations': findings,
        'limitations': [
            'Склейки — кандидаты по изменению изображения; вспышки и резкие движения могут давать ложные срабатывания.',
            'OCR анализирует выборку кадров. Тайминг появления и длительность текста между ними не измерены.',
            'Совпадение OCR с речью — эвристика, а не доказательство наличия синхронных субтитров.',
            'Тип хука и роли фрагментов определяются текстовыми признаками; визуальный сюжет, эмоции, музыку и фактическую достоверность нужно проверить редактору.',
            'Whisper может ошибаться, особенно на смешанной русской и китайской речи; его тайминги приблизительные.',
            'Автоматически не проверяются правильность тонов, перевода, контраст текста и точный размер шрифта.',
        ],
    }
