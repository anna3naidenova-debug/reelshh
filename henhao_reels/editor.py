"""Offline edit/preview/export pipeline. No downloads, paid services or shell interpolation."""
from datetime import datetime, timezone
import hashlib
import html
import json
import math
from pathlib import Path
import shutil
from uuid import uuid4

from .common import ROOT, AnalysisError, run, write_json
from .editor_ass import build_ass
from .editor_style import Font, load_style, wrap
from .media import probe
from .speech import transcribe, export_transcript
from .timeline import keep_intervals, map_captions, map_time, silence_intervals


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def ff(tools, args, log=None):
    result = run([tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-loglevel', 'info',
                  '-threads', '4', *args], timeout=3600)
    if log:
        Path(log).write_text(result.stderr, encoding='utf-8')
    return result


def asset(value, base):
    if not isinstance(value, dict):
        raise AnalysisError('Медиафайл должен быть объектом с path и rights.')
    rights = value.get('rights', {})
    if not all(isinstance(rights.get(k), str) and len(rights[k].strip()) >= 3 for k in ('source', 'permission')):
        raise AnalysisError('Для каждого файла заполните rights.source и rights.permission (основание использования).')
    path = (base / value['path']).expanduser().resolve()
    if not path.is_file():
        raise AnalysisError(f'Нет локального файла: {path}')
    return dict(value, path=str(path))


def finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise AnalysisError(f'{name}: нужно конечное число.')
    return float(value)


def validate_captions(captions, duration, font):
    if not captions:
        raise AnalysisError('Нет субтитров. Добавьте captions или проверьте распознавание речи.')
    previous = 0
    result = []
    for cap in captions:
        a, b = finite(cap['start'], 'start'), finite(cap['end'], 'end')
        if not 0 <= a < b <= duration+.001 or a < previous-.001:
            raise AnalysisError('Реплики должны идти по порядку, без пересечений, внутри исходной озвучки.')
        text = cap['text'].strip()
        if not text:
            raise AnalysisError('Пустой текст субтитров.')
        font.check(text)
        words = cap.get('words', [])
        last = a
        for word in words:
            wa, wb = finite(word['start'], 'word.start'), finite(word['end'], 'word.end')
            if not a-.001 <= wa < wb <= b+.001 or wa < last-.001 or not word['word'].strip():
                raise AnalysisError('Неверные тайминги слов в captions.')
            last = wb
        result.append(dict(cap, start=a, end=b, text=text))
        previous = b
    return result


def captions_from_speech(speech, style, font):
    cfg, lo, safe = style['captions'], style['layout'], style['safe']
    width = style['frame']['width']-safe['left']-safe['right']-2*lo['padding']
    result, group = [], []

    def flush():
        if group:
            result.append({'start': group[0]['start'], 'end': group[-1]['end'],
                           'text': ' '.join(w['word'].strip() for w in group), 'words': list(group),
                           'timing': 'whisper_words'})
            group.clear()

    for segment in speech['segments']:
        words = [dict(w) for w in segment.get('words', []) if w['end'] > w['start'] and w['word'].strip()]
        if not words:
            flush()
            result.append({'start': segment['start'], 'end': segment['end'], 'text': segment['text'],
                           'timing': 'segment_only'})
            continue
        for word in words:
            fits = True
            try:
                wrap(' '.join(w['word'].strip() for w in group+[word]), font, style['type']['subtitle'], width)
            except AnalysisError:
                fits = False
            if group and (len(group) >= cfg['max_words'] or word['end']-group[0]['start'] > cfg['max_seconds']
                          or word['start']-group[-1]['end'] > cfg['gap_seconds'] or not fits):
                flush()
            group.append(word)
        flush()
    return result


def map_overlays(items, spans, duration, fields):
    result = []
    for item in items:
        a, b = finite(item['start'], 'start'), finite(item['end'], 'end')
        if not 0 <= a < b <= duration+.001 or any(not item.get(k, '').strip() for k in fields):
            raise AnalysisError('Проверьте текст и исходные тайминги заголовков/карточек.')
        a, b = map_time(a, spans), map_time(b, spans)
        if b-a > .05:
            result.append(dict(item, start=a, end=b))
    if any(b['start'] < a['end'] for a, b in zip(result, result[1:])):
        raise AnalysisError('Заголовки или карточки пересекаются; упорядочьте их и разделите.')
    return result


def audio_length(path, tools):
    data = json.loads(run([tools.exe('ffprobe'), '-v', 'error', '-show_format', '-show_streams', '-of', 'json', path]).stdout)
    if not any(s['codec_type'] == 'audio' for s in data['streams']):
        raise AnalysisError(f'Нет звуковой дорожки: {path}')
    return float(data['format']['duration'])


def prepare_audio(plan, style, job, tools):
    sr, cfg = style['audio']['sample_rate'], style['audio']
    spans = plan['keep']
    graph = [f'[0:a]asplit={len(spans)}'+''.join(f'[s{i}]' for i in range(len(spans)))]
    for i, span in enumerate(spans):
        n = round(span['frames'] / style['frame']['fps'] * sr)
        fade = min(cfg['edge_fade_seconds'], (span['end']-span['start'])/4)
        graph.append(f'[s{i}]atrim=start={span["source_start"]}:end={span["source_end"]},asetpts=PTS-STARTPTS,'
                     f'apad,atrim=end_sample={n},afade=t=in:d={fade},'
                     f'afade=t=out:st={n/sr-fade}:d={fade}[a{i}]')
    graph.append(''.join(f'[a{i}]' for i in range(len(spans)))+f'concat=n={len(spans)}:v=0:a=1[a]')
    ff(tools, ['-i', job/'source.wav', '-filter_complex', ';'.join(graph), '-map', '[a]',
               '-ar', str(sr), '-c:a', 'pcm_s16le', job/'edited_voice.wav'], job/'audio_edit.log')
    # SFX uses code-generated sine chirps, never downloaded stock assets.
    import numpy as np
    import wave
    samples = np.zeros(round(plan['duration']*sr), dtype=np.float64)
    if cfg['generated_sfx']:
        length = round(cfg['generated_sfx_seconds']*sr)
        t = np.arange(length)/sr
        pulse = np.sin(2*np.pi*cfg['generated_sfx_hz']*(t-1.6*t*t))*np.sin(np.pi*np.arange(length)/length)**2
        for at in sorted({s['start'] for s in plan['shots'][1:]} | {c['start'] for c in plan['cards']}):
            start = round(at*sr)
            end = min(len(samples), start+length)
            samples[start:end] += pulse[:end-start]*cfg['generated_sfx_gain']
    with wave.open(str(job/'generated_sfx.wav'), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes((np.clip(samples, -1, 1)*32767).astype('<i2').tobytes())
    filters = [f'highpass=f={cfg["highpass_hz"]}']
    if cfg['denoise']:
        filters.append(f'afftdn=nf={cfg["denoise_db"]}')
    filters.append(f'loudnorm=I={cfg["lufs"]}:TP={cfg["true_peak_db"]}:LRA={cfg["loudness_range"]}')
    # First normalize the voice; mix music quietly beneath it; final two-pass normalization.
    ff(tools, ['-i', job/'edited_voice.wav', '-af', ','.join(filters), '-ar', str(sr),
               '-c:a', 'pcm_s16le', job/'normalized_voice.wav'])
    args = ['-i', job/'normalized_voice.wav', '-i', job/'generated_sfx.wav']
    mix = ['[0:a]anull[v]', '[1:a]anull[fx]']
    names = ['[v]', '[fx]']
    for i, extra in enumerate(plan['extra_audio'], 2):
        if extra['kind'] == 'music':
            args += ['-stream_loop', '-1']
        args += ['-i', extra['path']]
        gain = cfg['music_gain'] if extra['kind'] == 'music' else cfg['external_sfx_gain']
        delay = round(extra.get('at', 0)*1000)
        mix.append(f'[{i}:a]volume={gain},adelay={delay}:all=1[a{i}]')
        names.append(f'[a{i}]')
    mix.append(''.join(names)+f'amix=inputs={len(names)}:duration=first:normalize=0,atrim=duration={plan["duration"]}[mix]')
    ff(tools, args+['-filter_complex', ';'.join(mix), '-map', '[mix]', '-ar', str(sr), '-c:a', 'pcm_s16le', job/'mix.wav'])
    norm = f'loudnorm=I={cfg["lufs"]}:TP={cfg["true_peak_db"]}:LRA={cfg["loudness_range"]}'
    measured = ff(tools, ['-i', job/'mix.wav', '-af', norm+':print_format=json', '-f', 'null', '-'], job/'loudness_pass1.log')
    loudness = json.loads(measured.stderr[measured.stderr.rfind('{'):measured.stderr.rfind('}')+1])
    if not all(math.isfinite(float(loudness[k])) for k in ('input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset')):
        raise AnalysisError('Нельзя нормализовать пустой/слишком тихий звук. Проверьте озвучку.')
    norm += (f':measured_I={loudness["input_i"]}:measured_TP={loudness["input_tp"]}:'
             f'measured_LRA={loudness["input_lra"]}:measured_thresh={loudness["input_thresh"]}:'
             f'offset={loudness["target_offset"]}:linear=true')
    ff(tools, ['-i', job/'mix.wav', '-af', norm, '-ar', str(sr), '-ac', '2', '-c:a', 'pcm_s16le', job/'master.wav'])
    write_json(job/'audio_report.json', {'normalization': 'two_pass', 'measured_mix': loudness,
                                       'target_lufs': cfg['lufs'], 'target_true_peak_db': cfg['true_peak_db']})


def render_video(plan, style, job, tools, preview):
    cfg, fps = style['export'], style['frame']['fps']
    width = cfg['preview_width'] if preview else style['frame']['width']
    height = width*style['frame']['height']//style['frame']['width']
    height += height % 2
    tag = 'preview' if preview else 'final'
    folder = job/f'{tag}_parts'
    folder.mkdir(exist_ok=True)
    files = []
    for i, shot in enumerate(plan['shots']):
        target = folder/f'{i:05}.mp4'
        video = plan['videos'][shot['video']]
        duration = shot['frames']/fps
        args = ['-y']  # Only job-owned intermediate files can be replaced.
        if shot.get('loop'):
            args += ['-stream_loop', '-1']
        args += ['-ss', str(shot['source_start']), '-i', video['path']]
        mode = video.get('fit', style['layout']['video_fit'])
        if mode == 'cover':
            vf = f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}'
        else:
            vf = f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={style["palette"]["dark"]}'
        vf += f',setsar=1,fps={fps},trim=end_frame={shot["frames"]},setpts=PTS-STARTPTS,format=yuv420p'
        transition = style['animation']
        if transition['transition'] == 'dip':
            d = min(transition['transition_seconds'], duration/4)
            if i:
                vf += f',fade=t=in:d={d}:color={style["palette"]["dark"]}'
            if i < len(plan['shots'])-1:
                vf += f',fade=t=out:st={duration-d}:d={d}:color={style["palette"]["dark"]}'
        ff(tools, args+['-an', '-vf', vf, '-frames:v', str(shot['frames']), '-c:v', 'libx264',
                       '-crf', str(cfg['preview_crf'] if preview else cfg['final_crf']),
                       '-preset', cfg['preset'], '-threads', str(cfg['threads']), target], folder/f'{i:05}.log')
        files.append(target)
    # concat demuxer paths use their own escaping, never shell escaping.
    concat = folder/'concat.txt'
    concat.write_text(''.join("file '"+str(p).replace("'", "'\\''")+"'\n" for p in files))
    # A relative ASS filename in job cwd avoids filtergraph injection from filesystem names.
    target = job/f'{tag}.mp4'
    args = [tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-y', '-filter_threads', str(cfg['threads']),
            '-f', 'concat', '-safe', '0', '-i', concat, '-i', job/'master.wav',
            '-vf', 'ass=overlay.ass:fontsdir=fonts', '-map', '0:v:0', '-map', '1:a:0',
            '-frames:v', str(plan['frames']), '-t', str(plan['duration']), '-fps_mode', 'cfr',
            '-c:v', 'libx264', '-preset', cfg['preset'], '-crf', str(cfg['preview_crf'] if preview else cfg['final_crf']),
            '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709',
            '-threads', str(cfg['threads']), '-c:a', 'aac', '-b:a', cfg['audio_bitrate'],
            '-ar', str(style['audio']['sample_rate']), '-movflags', '+faststart', target]
    import subprocess
    result = subprocess.run([str(a) for a in args], cwd=job, text=True, capture_output=True, timeout=3600)
    (job/f'{tag}_render.log').write_text(result.stderr, encoding='utf-8')
    if result.returncode:
        raise AnalysisError(f'Рендер: {result.stderr[-3000:]}')
    return target


def verify_video(path, plan, style, tools, final=False):
    meta = probe(path, tools, style['export']['max_duration_seconds'])
    data = json.loads(run([tools.exe('ffprobe'), '-v', 'error', '-show_streams', '-of', 'json', path]).stdout)
    audio = next(s for s in data['streams'] if s['codec_type'] == 'audio')
    video = next(s for s in data['streams'] if s['codec_type'] == 'video')
    checks = {'h264': meta['video_codec'] == 'h264', 'fps_30': abs(meta['fps']-30) < .001,
              'aac_48k': audio['codec_name'] == 'aac' and int(audio['sample_rate']) == 48000,
              'frame_count': int(video['nb_frames']) == plan['frames'],
              'duration': abs(meta['duration']-plan['duration']) < .08,
              'av_duration': abs(float(video['duration'])-float(audio['duration'])) < .08,
              'pixel_format': video['pix_fmt'] == 'yuv420p'}
    if final:
        checks['1080x1920'] = (meta['width'], meta['height']) == (1080, 1920)
    ff(tools, ['-v', 'error', '-i', path, '-map', '0:v', '-map', '0:a', '-f', 'null', '-'])
    checks['full_decode'] = True
    result = ff(tools, ['-i', path, '-vn', '-af', 'loudnorm=print_format=json', '-f', 'null', '-'])
    loudness = json.loads(result.stderr[result.stderr.rfind('{'):result.stderr.rfind('}')+1])
    checks['no_audio_overload'] = float(loudness['input_tp']) <= 0
    checks['voice_loudness'] = abs(float(loudness['input_i'])-style['audio']['lufs']) <= 1.5
    report = {'checks': checks, 'passed': all(checks.values()), 'media': meta,
              'audio_duration': audio['duration'], 'video_frames': video['nb_frames'],
              'measured_lufs': float(loudness['input_i']), 'measured_true_peak_db': float(loudness['input_tp'])}
    write_json(path.with_suffix('.checks.json'), report)
    if not report['passed']:
        raise AnalysisError(f'Экспорт не прошёл техническую проверку: {checks}')
    return report


def preview_page(job, plan, style):
    e = html.escape
    caps = ''.join(f'<tr><td>{c["start"]:.2f}–{c["end"]:.2f}</td><td>{e(c["text"])}</td><td>{e(c.get("timing", "manual"))}</td></tr>' for c in plan['captions'])
    cuts = ''.join(f'<tr><td>{s["source_start"]:.3f}–{s["source_end"]:.3f}</td><td>{s["start"]:.3f}–{s["end"]:.3f}</td></tr>' for s in plan['keep'])
    warnings = ''.join(f'<li>{e(w)}</li>' for w in plan['warnings'])
    import shlex
    command = html.escape('./reels export ' + shlex.quote(str(job)) + ' --reviewed')
    css = '''body{background:var(--dark);color:var(--light);font:17px system-ui;max-width:1080px;margin:32px auto;padding:24px}video{display:block;width:min(360px,100%);border:1px solid var(--muted)}table{border-collapse:collapse;width:100%;margin:24px 0}td,th{text-align:left;padding:12px;border-bottom:1px solid var(--muted)}code{overflow-wrap:anywhere}a{color:var(--accent)}.stage{position:relative;width:min(360px,100%)}#safe{position:absolute;pointer-events:none;border:1px dashed var(--accent);display:none}button{padding:12px;margin:16px 0}'''
    variables = ';'.join('--'+k+':'+v for k, v in style['palette'].items())
    zone = ';'.join(k+':'+str(style['safe'][k]/(1080 if k in ('left','right') else 1920)*100)+'%' for k in ('left','right','top','bottom'))
    css += ':root{' + variables + '}#safe{' + zone + '}'
    (job/'preview.html').write_text(f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>HĚN HĂO — предпросмотр</title>
<style>{css}</style>
<h1>HĚN HĂO · предпросмотр</h1><p>{plan['duration']:.2f} с · сокращено {plan['removed_seconds']:.2f} с пауз. Финал: 1080 × 1920, 30 FPS.</p>
<div class="stage"><video controls playsinline preload="metadata" src="preview.mp4"></video><div id="safe"></div></div><button onclick="let e=document.getElementById('safe');e.style.display=e.style.display==='block'?'none':'block'">Показать / скрыть безопасную зону</button>
<p>Просмотрите ролик целиком. Проверьте речь, тоны, китайский текст, чтение с телефона, склейки и громкость. Рамка — ориентир; интерфейс Instagram может отличаться.</p><ul>{warnings}</ul>
<p>После проверки, из каталога проекта:</p><pre><code>{command}</code></pre>
<p>Правка реплик/таймингов: измените исходный JSON и выполните <code>./reels edit проект.json</code> заново.</p>
<h2>Субтитры</h2><table><tr><th>Таймлайн, с</th><th>Текст</th><th>Тайминги</th></tr>{caps}</table><h2>Карта сокращений</h2><table><tr><th>В исходном голосе, с</th><th>В ролике, с</th></tr>{cuts}</table><p><a href="plan.json">Таймлайн JSON</a> · <a href="licenses.json">Источники и права</a> · <a href="preview.checks.json">Техническая проверка</a></p></html>''', encoding='utf-8')


def prepare(project_path, output_root, tools):
    style, font = load_style(tools.rules)
    project_path = project_path.expanduser().resolve()
    project = json.loads(project_path.read_text(encoding='utf-8'))
    base = project_path.parent
    if project.get('version') != 1 or project.get('mode', 'linked') not in ('linked', 'voiceover'):
        raise AnalysisError('JSON проекта: version=1, mode=linked или voiceover.')
    videos = [asset(v, base) for v in project['videos']]
    if not videos or (project.get('mode', 'linked') == 'linked' and len(videos) != 1):
        raise AnalysisError('linked: одно связанное видео; voiceover: один или несколько исходников.')
    for video in videos:
        if video.get('fit', style['layout']['video_fit']) not in ('cover', 'contain'):
            raise AnalysisError('fit должен быть cover или contain.')
        video['media'] = probe(video['path'], tools, style['export']['max_duration_seconds'])
    voice = asset(project['voiceover'], base) if project.get('mode') == 'voiceover' else videos[0]
    duration = audio_length(voice['path'], tools)
    if not .2 < duration <= style['export']['max_duration_seconds']:
        raise AnalysisError('Длительность озвучки вне рабочего диапазона.')
    if project.get('mode', 'linked') == 'linked':
        duration = min(duration, videos[0]['media']['duration'])
    output_root = output_root.expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    job = output_root/(datetime.now(timezone.utc).strftime('edit-%Y%m%dT%H%M%SZ-')+uuid4().hex[:8])
    job.mkdir()
    print(f'Монтаж: {job}', flush=True)
    (job/'rules_snapshot.md').write_text(tools.rules, encoding='utf-8')
    (job/'tools_snapshot.md').write_text(tools.documentation, encoding='utf-8')
    write_json(job/'project_snapshot.json', project)
    (job/'fonts').mkdir()
    font_path = job/'fonts'/'brand.ttf'
    shutil.copyfile(style['font']['file'], font_path)
    style['font']['file'] = str(font_path)
    write_json(job/'style.json', style)
    try:
        print('1/4 Озвучка, тайминги и безопасное сокращение пауз…', flush=True)
        ff(tools, ['-i', voice['path'], '-vn', '-t', str(duration), '-ac', '1',
                   '-af', f'aresample={style["audio"]["sample_rate"]}:async=1:first_pts=0',
                   '-ar', str(style['audio']['sample_rate']), '-c:a', 'pcm_s16le', job/'source.wav'])
        quiet = silence_intervals(job/'source.wav', duration, tools, style)
        warnings = ['Проверьте слова, перевод, пиньинь и произношение перед публикацией.']
        if 'captions' in project:
            captions = project['captions']
        else:
            if sum(b-a for a, b in quiet) > duration*.98:
                raise AnalysisError('Почти вся дорожка тихая. Распознавание не запущено; добавьте запись речи.')
            asr = project.get('asr', {})
            speech = transcribe(job/'source.wav', asr.get('model', 'tiny'), asr.get('language', 'auto'), style['export']['threads'])
            export_transcript(speech, job)
            captions = captions_from_speech(speech, style, font)
            warnings.append('Whisper — автоматический черновик, требуется редакторская проверка.')
        captions = validate_captions(captions, duration, font)
        protected = [[w['start'], w['end']] for c in captions for w in (c.get('words') or [c])]
        spans = keep_intervals(duration, quiet, protected, style, project.get('remove_pauses', True))
        mapped = map_captions(captions, spans)
        frames = sum(s['frames'] for s in spans)
        end = frames/style['frame']['fps']
        shots = []
        if project.get('mode', 'linked') == 'linked':
            shots = [dict(s, video=0) for s in spans]
        else:
            # Default B-roll changes at speech boundaries; explicit shot anchors use caption indices.
            requests = project.get('shots') or [{'caption': i, 'video': i % len(videos), 'source_start': 0, 'loop': True}
                                               for i in range(len(mapped))]
            previous = -1
            for request in requests:
                index = request['caption']
                if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(mapped) or index <= previous:
                    raise AnalysisError('shots.caption: возрастающие индексы реплик от нуля.')
                vi = request['video']
                if isinstance(vi, bool) or not isinstance(vi, int) or not 0 <= vi < len(videos):
                    raise AnalysisError('shots.video: неверный индекс видео.')
                start = round(mapped[index]['start']*30)/30 if shots else 0
                if shots and start <= shots[-1]['start']:
                    raise AnalysisError('Перебивки попали в один кадр.')
                shots.append(dict(request, start=start, source_start=finite(request.get('source_start', 0), 'source_start')))
                previous = index
            for i, shot in enumerate(shots):
                shot['end'] = shots[i+1]['start'] if i+1 < len(shots) else end
                shot['frames'] = round((shot['end']-shot['start'])*30)
                available = videos[shot['video']]['media']['duration']
                if not 0 <= shot['source_start'] < available:
                    raise AnalysisError('Перебивка начинается за пределами исходника.')
                if not shot.get('loop') and shot['source_start']+shot['frames']/30 > available+.001:
                    raise AnalysisError('Перебивка короче реплики. Выберите более длинную или явно loop=true.')
        extra_audio = []
        if project.get('music'):
            extra_audio.append(dict(asset(project['music'], base), kind='music'))
        for sfx in project.get('sound_effects', []):
            extra = dict(asset(sfx, base), kind='sfx')
            at = finite(extra.get('at', 0), 'sound_effects.at')
            if not 0 <= at < duration:
                raise AnalysisError('Эффект вне исходной озвучки.')
            extra['at'] = map_time(at, spans)
            extra_audio.append(extra)
        for extra in extra_audio:
            audio_length(extra['path'], tools)
        if any(c.get('timing') == 'estimated' for c in captions):
            warnings.append('В демо тайминги слов приблизительные; проверьте на слух.')
        plan = {'version': 1, 'mode': project.get('mode', 'linked'), 'videos': videos, 'voice': voice,
                'source_duration': duration, 'duration': end, 'frames': frames, 'quiet': quiet, 'keep': spans,
                'removed_seconds': duration-end, 'captions': mapped, 'shots': shots, 'extra_audio': extra_audio,
                'titles': map_overlays(project.get('titles', []), spans, duration, ['text']),
                'cards': map_overlays(project.get('cards', []), spans, duration, ['hanzi', 'pinyin', 'translation']),
                'warnings': warnings}
        write_json(job/'plan.json', plan)
        ass, events = build_ass(plan, style, font)
        (job/'overlay.ass').write_text(ass, encoding='utf-8')
        write_json(job/'text_layout.json', events)
        licenses = [{'path': a['path'], **a['rights']} for a in videos+[voice]+extra_audio]
        if style['audio']['generated_sfx']:
            licenses.append({'path': 'generated_sfx.wav', 'source': 'henhao_reels/editor.py',
                             'permission': 'Синтезированный сигнал собственного генератора проекта; сторонних записей нет.'})
        write_json(job/'licenses.json', licenses)
        print('2/4 Монтаж и выравнивание звука, графика и субтитры…', flush=True)
        prepare_audio(plan, style, job, tools)
        print('3/4 Предпросмотр…', flush=True)
        video = render_video(plan, style, job, tools, True)
        print('4/4 Полное декодирование и техническая проверка…', flush=True)
        verify_video(video, plan, style, tools)
        preview_page(job, plan, style)
        sealed = [job/n for n in ('plan.json', 'style.json', 'overlay.ass', 'master.wav', 'preview.mp4', 'project_snapshot.json')]
        sealed += [font_path, project_path] + [Path(a['path']) for a in videos+[voice]+extra_audio]
        write_json(job/'preview_manifest.json', {'files': {str(p): fingerprint(p) for p in sealed}})
        print(f'Предпросмотр: {job/"preview.html"}\nВидео: {video}', flush=True)
        return job
    except Exception as exc:
        write_json(job/'error.json', {'status': 'failed', 'message': str(exc)})
        raise


def export(job, tools, reviewed=False):
    job = job.expanduser().resolve()
    if not reviewed:
        raise AnalysisError('Сначала просмотрите preview.html, затем запустите export с --reviewed.')
    if (job/'final.mp4').exists():
        raise AnalysisError('Финальный файл уже существует. Для новой версии создайте новый предпросмотр.')
    manifest = json.loads((job/'preview_manifest.json').read_text())
    for name, digest in manifest['files'].items():
        if not Path(name).is_file() or fingerprint(name) != digest:
            raise AnalysisError(f'После предпросмотра изменился файл {name}. Выполните reels edit заново.')
    plan = json.loads((job/'plan.json').read_text())
    style = json.loads((job/'style.json').read_text())
    print('Финальный экспорт 1080 × 1920, 30 FPS…', flush=True)
    video = render_video(plan, style, job, tools, False)
    report = verify_video(video, plan, style, tools, True)
    write_json(job/'export.json', {'status': 'completed', 'operator_review_flag': True, 'file': str(video), 'checks': report})
    print(f'Готово: {video}', flush=True)
    return video
