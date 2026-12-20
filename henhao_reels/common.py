from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


class AnalysisError(Exception):
    pass


class SourceRequired(AnalysisError):
    pass


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def run(args, *, timeout=600, env=None):
    try:
        result = subprocess.run([str(x) for x in args], capture_output=True, text=True,
                                timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AnalysisError(f'Не удалось выполнить {Path(str(args[0])).name}: {exc}') from exc
    if result.returncode:
        raise AnalysisError(f'{Path(str(args[0])).name}: {result.stderr[-3000:]}')
    return result


@dataclass
class Tools:
    bin: Path
    rules: str
    documentation: str

    @classmethod
    def load(cls):
        documentation = (ROOT / 'TOOLS.md').read_text(encoding='utf-8')
        match = re.search(r'`(/[^`\n]+/envs/[^`\n]+/bin)`', documentation)
        if not match:
            raise AnalysisError('В TOOLS.md не найден каталог исполняемых файлов окружения.')
        tools = cls(Path(match[1]), (ROOT / 'RULES.md').read_text(encoding='utf-8'), documentation)
        for name in ('ffmpeg', 'ffprobe', 'python', 'whisper', 'yt-dlp'):
            if not (tools.bin / name).is_file():
                raise AnalysisError(f'Не найден {tools.bin / name}; проверьте TOOLS.md.')
        return tools

    def exe(self, name):
        return self.bin / name

    def env(self):
        return dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ.get('PATH', ''))


def timestamp(seconds, comma=False):
    ms = max(0, round(seconds * 1000))
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return f'{hours:02}:{minutes:02}:{seconds:02}{"," if comma else "."}{ms:03}'
