import hashlib
from pathlib import Path

from .common import AnalysisError, timestamp, write_json


def transcribe(wav, model_name, language, threads, allow_download=False):
    import torch
    import whisper
    torch.set_num_threads(threads)
    cache = Path.home() / '.cache/whisper'
    url = whisper._MODELS[model_name]
    weights = cache / url.rsplit('/', 1)[-1]
    if not allow_download:
        if not weights.is_file():
            raise AnalysisError(f'Модель {model_name} не найдена в {cache}. Используйте установленную tiny '
                                'или явно разрешите бесплатную загрузку весов флагом --allow-model-download.')
        digest = hashlib.sha256()
        with weights.open('rb') as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b''):
                digest.update(block)
        if digest.hexdigest() != url.split('/')[-2]:
            raise AnalysisError('Контрольная сумма модели Whisper не совпала. Повторно установите модель.')
    model = whisper.load_model(model_name, device='cpu', download_root=str(cache))
    result = model.transcribe(str(wav), language=None if language == 'auto' else language,
                              task='transcribe', word_timestamps=True, fp16=False, verbose=None,
                              temperature=0, condition_on_previous_text=False)
    segments = []
    for s in result['segments']:
        if not s['text'].strip():
            continue
        segments.append({'start': float(s['start']), 'end': float(s['end']), 'text': s['text'].strip(),
                         'avg_logprob': float(s['avg_logprob']), 'no_speech_prob': float(s['no_speech_prob']),
                         'needs_review': s['avg_logprob'] < -1 or s['no_speech_prob'] > .6,
                         'words': [{'start': float(w['start']), 'end': float(w['end']),
                                    'word': w['word'], 'probability': float(w['probability'])}
                                   for w in s.get('words', [])]})
    return {'status': 'completed', 'model': model_name, 'language': result['language'],
            'text': result['text'].strip(), 'segments': segments}


def export_transcript(speech, output):
    write_json(output / 'transcript.json', speech)
    srt, vtt = [], ['WEBVTT\n']
    for i, segment in enumerate(speech['segments'], 1):
        srt.append(f'{i}\n{timestamp(segment["start"], True)} --> {timestamp(segment["end"], True)}\n{segment["text"]}\n')
        vtt.append(f'{timestamp(segment["start"])} --> {timestamp(segment["end"])}\n{segment["text"]}\n')
    (output / 'transcript.srt').write_text('\n'.join(srt), encoding='utf-8')
    (output / 'transcript.vtt').write_text('\n'.join(vtt), encoding='utf-8')
    (output / 'transcript.txt').write_text(speech['text'] + '\n', encoding='utf-8')
