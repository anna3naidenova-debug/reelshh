import json
import re

from .common import AnalysisError

LESSONS = {
    'slow': {
        'title': 'Как попросить говорить помедленнее', 'keywords': ['язык', 'учить', 'говор', 'learn', 'language', '中文', '学习'],
        'chinese': '请慢点说。', 'pinyin': 'Qǐng màn diǎn shuō.', 'translation': 'Пожалуйста, говорите помедленнее.',
        'explanation': '请 — вежливая просьба, 慢点 — помедленнее, 说 — говорить.',
        'situation': 'Собеседник говорит слишком быстро, и вы теряете нить разговора.',
        'hook': 'Слишком быстрая китайская речь? Попросите говорить медленнее.',
        'cta': 'Сохраните фразу перед следующим разговором на китайском.',
    },
    'metro': {
        'title': 'Как спросить, где метро', 'keywords': ['метро', 'дорог', 'станц', 'subway', 'metro', '地铁'],
        'chinese': '请问，地铁站在哪儿？', 'pinyin': 'Qǐngwèn, dìtiězhàn zài nǎr?', 'translation': 'Подскажите, где станция метро?',
        'explanation': '请问 — вежливое начало вопроса. 地铁站 — станция метро, 在哪儿 — где находится.',
        'situation': 'Вы ищете метро в незнакомом районе и хотите спросить дорогу.',
        'hook': 'Где метро? Спросите по-китайски.',
        'cta': 'Сохраните фразу для прогулки по китайскому городу.',
    },
    'coffee': {
        'title': 'Как сказать, что хочется кофе', 'keywords': ['кофе', 'кафе', 'coffee', 'cafe', '咖啡'],
        'chinese': '我想喝咖啡。', 'pinyin': 'Wǒ xiǎng hē kāfēi.', 'translation': 'Я хочу выпить кофе.',
        'explanation': '我 — я, 想喝 — хочу выпить, 咖啡 — кофе.',
        'situation': 'Вы обсуждаете с другом, что выпить после прогулки.',
        'hook': 'Хочется кофе? Скажите это по-китайски.',
        'cta': 'Напишите в комментариях, что вы любите пить.',
    },
}
# 我 想 喝 咖 啡: five syllables; dictionaries use the lexical tone on 我/想.


def make_scenario(source, analysis, rules, topic='auto', lesson_path=None):
    if lesson_path:
        lesson = json.loads(lesson_path.read_text(encoding='utf-8'))
        required = ('title', 'chinese', 'pinyin', 'translation', 'explanation', 'situation', 'hook', 'cta')
        if not isinstance(lesson, dict) or any(not isinstance(lesson.get(k), str) or not lesson[k].strip() for k in required):
            raise AnalysisError('В lesson.json нужны непустые строки: ' + ', '.join(required))
        choice, basis = 'custom', 'Пользовательская учебная карточка; языковая проверка обязательна.'
    else:
        text = (source['text'] + ' ' + ' '.join(analysis['hook']['onscreen_text'])).casefold()
        if topic == 'auto':
            scores = {name: sum(word in text for word in item['keywords']) for name, item in LESSONS.items()}
            choice = max(scores, key=scores.get) if max(scores.values()) else 'slow'
            basis = ('Тема выбрана по словам из распознанной речи и экранного текста.' if max(scores.values())
                     else 'Тема исходника не определена. Предложена универсальная ситуация общения на китайском; переносится приём подачи.')
        else:
            choice, basis = topic, 'Учебная тема выбрана параметром --topic.'
        lesson = LESSONS[choice]
    hook_type = analysis['hook']['type_hypothesis']
    voice_hook = lesson['hook']
    if hook_type == 'ошибка / предупреждение':
        voice_hook = 'Не хватает слов в разговоре? Начните с этой короткой фразы.'
    phrase = f'{lesson["chinese"]}\n{lesson["pinyin"]}\n{lesson["translation"]}'
    reference_pace = analysis['editing_summary']['mean_shot_duration']
    if reference_pace < 1.5:
        pace_note = (f'В исходнике средний план {reference_pace:.2f} с. Сохранить короткие перебивки в ситуации, '
                     'но замедлиться на учебной фразе: минимум 5 с с тремя строками текста.')
        opening_edit = 'Быстрый вход и короткая перебивка в первые 3 с; заголовок сохраняется при склейке.'
    elif reference_pace > 5:
        pace_note = (f'В исходнике средний план {reference_pace:.2f} с. Для учебного Reels добавить смену крупности '
                     'после хука и перед разбором; показ фразы оставить непрерывным.')
        opening_edit = 'Сразу показать лицо и заголовок; после хука сменить крупность, убрав затянутое вступление.'
    else:
        pace_note = (f'В исходнике средний план {reference_pace:.2f} с. Этот ритм можно перенести на перебивки ситуации; '
                     'фразу и пиньинь удерживать дольше, без склейки внутри произнесения.')
        opening_edit = 'Крупный план; заголовок появляется сразу, одно оранжевое выделение.'
    rows = [
        (0, 3, 'Хук', voice_hook, lesson['title'], opening_edit),
        (3, 7, 'Ситуация', lesson['situation'], 'Знакомая ситуация → полезная фраза', 'Короткая постановочная перебивка под ситуацию; смысл должен читаться без звука.'),
        (7, 12, 'Фраза', lesson['chinese'], phrase, 'Показать три строки. Произнести фразу целиком, без склейки внутри слова.'),
        (12, 19, 'Разбор', lesson['explanation'], lesson['explanation'], 'Выделять части по очереди; не уменьшать текст, при необходимости разделить на карточки.'),
        (19, 25, 'Применение', f'Теперь повторите: {lesson["chinese"]}', phrase, 'Вернуться к ситуации. После произнесения оставить паузу для повторения; текст остаётся в кадре.'),
        (25, 30, 'Одно действие', lesson['cta'], 'HĚN HĂO · ' + lesson['cta'], 'Финальный кадр с названием школы; голос остаётся главным звуковым слоем.'),
    ]
    colors = list(dict.fromkeys(re.findall(r'#[0-9A-Fa-f]{6}', rules)))
    return {'status': 'editorial_draft', 'generator': 'local_templates', 'topic': choice,
            'title': lesson['title'], 'selection_basis': basis, 'lesson': lesson,
            'source_inspiration': {'hook_hypothesis': hook_type,
                                   'mean_shot_duration': reference_pace,
                                   'first_three_seconds': analysis['hook']['speech'],
                                   'note': 'Заимствуется схема подачи, а не утверждения или текст исходного автора.'},
            'duration': 30, 'format': '1080×1920, 30 FPS', 'palette': colors,
            'pace_note': pace_note,
            'shots': [{'start': a, 'end': b, 'role': role, 'voice': voice, 'screen': screen, 'edit': edit}
                      for a, b, role, voice, screen, edit in rows],
            'review': ['Проверить иероглифы, пиньинь, перевод и произношение с преподавателем.',
                       'Пиньинь в карточках передаёт словарные тоны; изменения тонов в связной речи разобрать при необходимости.',
                       'Проверить длительность реплик при записи и читаемость субтитров на телефоне.',
                       'Это локальный шаблонный черновик, не результат генеративной модели и не новое согласованное правило.']}
