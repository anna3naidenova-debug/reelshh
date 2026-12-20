import json
from pathlib import Path
import re
from urllib.parse import urlparse

from .common import AnalysisError, SourceRequired, run, write_json


def canonical_reel(source):
    parsed = urlparse(source)
    if parsed.scheme not in ('http', 'https') or parsed.hostname not in (
            'instagram.com', 'www.instagram.com', 'm.instagram.com') or parsed.username or parsed.password:
        raise AnalysisError('Нужна публичная ссылка instagram.com/reel/… или путь к видеофайлу.')
    match = re.fullmatch(r'/(?:reel|reels)/([A-Za-z0-9_-]+)/?', parsed.path)
    if not match:
        raise AnalysisError('Нужна прямая ссылка на Reels вида https://www.instagram.com/reel/ID/.')
    return f'https://www.instagram.com/reel/{match[1]}/'


def acquire(source, output, tools, downloader=None):
    if not source.startswith(('http://', 'https://')):
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise AnalysisError(f'Видео не найдено: {path}')
        return path, {'kind': 'local', 'file': path.name}
    url = canonical_reel(source)
    if downloader is None:
        import yt_dlp
        downloader = yt_dlp.YoutubeDL
    folder = output / 'source'
    folder.mkdir()
    # Python API does not load yt-dlp CLI configs. Never pass cookies, netrc or credentials.
    options = {
        'outtmpl': str(folder / '%(id)s.%(ext)s'), 'format': 'bv*+ba/b',
        'merge_output_format': 'mp4', 'ffmpeg_location': str(tools.bin),
        'noplaylist': True, 'playlistend': 1, 'socket_timeout': 20, 'retries': 1,
        'fragment_retries': 1, 'quiet': True, 'no_warnings': True,
        'usenetrc': False, 'cookiefile': None, 'cookiesfrombrowser': None,
        'username': None, 'password': None, 'overwrites': False,
        'cachedir': False, 'restrictfilenames': True,
    }
    try:
        with downloader(options) as client:
            info = client.extract_info(url, download=True)
        files = [p for p in folder.iterdir() if p.suffix.lower() in ('.mp4', '.mov', '.mkv', '.webm')]
        merged = [p for p in files if '.f' not in p.stem]
        candidates = merged or files
        if len(candidates) != 1:
            raise ValueError('Не получен один готовый видеофайл.')
        return candidates[0], {'kind': 'instagram', 'url': url, 'title': (info or {}).get('title', '')}
    except Exception as exc:
        message = ('Не удалось загрузить Reels без авторизации. Пришлите исходный видеофайл '
                   '(MP4/MOV) или укажите путь к нему. Авторизацию, cookies и обход ограничений не используем.')
        write_json(output / 'source_required.json', {
            'status': 'source_required', 'message': message, 'url': url,
            'reason': str(exc)[-1500:], 'authentication_used': False,
        })
        raise SourceRequired(message) from exc


def probe(path, tools, max_duration):
    data = json.loads(run([tools.exe('ffprobe'), '-v', 'error', '-show_streams',
                          '-show_format', '-of', 'json', path]).stdout)
    stream = next((s for s in data['streams'] if s['codec_type'] == 'video'
                   and not s.get('disposition', {}).get('attached_pic')), None)
    if not stream:
        raise AnalysisError('В файле нет видеодорожки.')
    duration = float(data['format'].get('duration') or stream.get('duration') or 0)
    if not 0 < duration <= max_duration:
        raise AnalysisError(f'Длительность должна быть от 0 до {max_duration:g} с; получено {duration:g} с.')
    rate = stream.get('avg_frame_rate', '0/1').split('/')
    fps = float(rate[0]) / (float(rate[1]) or 1)
    rotation = next((float(s.get('rotation', 0)) for s in stream.get('side_data_list', [])
                     if 'rotation' in s), float(stream.get('tags', {}).get('rotate', 0)))
    width, height = stream['width'], stream['height']
    if round(rotation) % 180:
        width, height = height, width
    return {'duration': duration, 'width': width, 'height': height, 'fps': fps,
            'rotation': rotation, 'video_codec': stream.get('codec_name'),
            'has_audio': any(s['codec_type'] == 'audio' for s in data['streams']),
            'subtitle_tracks': [s.get('codec_name') for s in data['streams'] if s['codec_type'] == 'subtitle']}


def scenes(path, output, tools, duration, threshold):
    result = run([tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-i', path, '-an',
                  '-vf', f"setpts=PTS-STARTPTS,scale=320:-2,select='gt(scene,{threshold})',metadata=print",
                  '-fps_mode', 'vfr', '-f', 'null', '-'], timeout=max(120, duration * 3))
    (output / 'scenes.log').write_text(result.stderr, encoding='utf-8')
    cuts, current = [], None
    for line in result.stderr.splitlines():
        match = re.search(r'pts_time:([\d.eE+-]+)', line)
        if match:
            current = float(match[1])
        score = re.search(r'lavfi.scene_score=([\d.eE+-]+)', line)
        if score and current is not None and .04 < current < duration - .04:
            if not cuts or current - cuts[-1]['time'] > .1:
                cuts.append({'time': round(current, 3), 'score': float(score[1])})
    boundaries = [0., *[c['time'] for c in cuts], duration]
    shots = [{'start': round(a, 3), 'end': round(b, 3), 'duration': round(b-a, 3)}
             for a, b in zip(boundaries, boundaries[1:])]
    return {'threshold': threshold, 'cuts': cuts, 'shots': shots,
            'mean_shot_duration': duration / len(shots), 'cuts_per_minute': len(cuts) * 60 / duration}


def frames(path, output, tools, duration, sample_every, max_frames):
    folder = output / 'frames'
    folder.mkdir()
    interval = max(sample_every, max(0, duration - 3) / max(1, max_frames - 8))
    expression = f"isnan(prev_selected_t)+if(lt(t,3),gte(t-prev_selected_t,0.5),gte(t-prev_selected_t,{interval}))"
    result = run([tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-i', path, '-an',
                  '-vf', f"setpts=PTS-STARTPTS,select='{expression}',scale='min(iw,1080)':-2,showinfo",
                  '-fps_mode', 'vfr', '-frames:v', str(max_frames), '-start_number', '0',
                  folder / '%06d.png'], timeout=max(120, duration * 3))
    times = [float(t) for t in re.findall(r'\bn:\s*\d+\s+pts:.*?pts_time:([\d.eE+-]+)', result.stderr)]
    files = sorted(folder.glob('*.png'))
    if len(files) != len(times) or not files:
        raise AnalysisError('Не удалось сопоставить извлечённые кадры с таймингами FFmpeg.')
    return [{'file': str(p.relative_to(output)), 'time': round(t, 3)} for p, t in zip(files, times)]


def audio(path, output, tools, duration):
    target = output / 'audio.wav'
    run([tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-loglevel', 'error',
         '-i', path, '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', target],
        timeout=max(120, duration * 2))
    result = run([tools.exe('ffmpeg'), '-nostdin', '-hide_banner', '-i', target,
                  '-af', 'silencedetect=n=-35dB:d=0.4', '-f', 'null', '-'])
    spans, start = [], None
    for line in result.stderr.splitlines():
        match = re.search(r'silence_start: ([\d.eE+-]+)', line)
        if match:
            start = max(0., float(match[1]))
        match = re.search(r'silence_end: ([\d.eE+-]+)', line)
        if match and start is not None:
            spans.append({'start': start, 'end': min(duration, float(match[1]))})
            start = None
    if start is not None:
        spans.append({'start': start, 'end': duration})
    return target, {'quiet_intervals': spans, 'quiet_ratio': sum(max(0, s['end']-s['start']) for s in spans)/duration,
                    'threshold_db': -35, 'minimum_duration': .4}
