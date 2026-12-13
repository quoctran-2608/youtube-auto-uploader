"""Run yt-dlp as a separate process for public YouTube downloads."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit


VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
LIST_ID = re.compile(r'[A-Za-z0-9_-]{10,}')
PUBLIC_MEDIA = 'availability =? public & !is_live & live_status !=? is_upcoming'
TABS = {'videos', 'shorts', 'streams'}
DOWNLOAD_TOOLS = ('yt-dlp', 'ffmpeg', 'ffprobe', 'deno')
APP_ROOT = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def source_url(value):
    error = 'Dán link video, playlist hoặc kênh YouTube.'
    try:
        url = urlsplit(value.strip())
        if (url.scheme not in ('https', 'http') or url.netloc.lower() not in
                ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be')):
            raise ValueError(error)
        query = parse_qs(url.query)
        parts = unquote(url.path).strip('/').split('/')
        playlist = query.get('list', [''])[0]
        if (parts in (['watch'], ['playlist']) or url.netloc.lower() == 'youtu.be') and LIST_ID.fullmatch(playlist):
            return f'https://www.youtube.com/playlist?list={playlist}'
        video = query.get('v', [''])[0] if parts == ['watch'] else ''
        if (len(parts) == 2 and parts[0] in ('shorts', 'live') or
                len(parts) == 1 and url.netloc.lower() == 'youtu.be'):
            video = parts[-1]
        if VIDEO_ID.fullmatch(video):
            return f'https://www.youtube.com/watch?v={video}'
        if url.netloc.lower() == 'youtu.be':
            raise ValueError(error)
        if parts and re.fullmatch(r'@[\w.\-·]+', parts[0]):
            channel, suffix = parts[:1], parts[1:]
        elif len(parts) >= 2 and parts[0] in ('channel', 'c', 'user') and re.fullmatch(r'[\w.\-]+', parts[1]):
            channel, suffix = parts[:2], parts[2:]
        else:
            raise ValueError(error)
        if suffix and suffix != ['featured'] and (len(suffix) != 1 or suffix[0] not in TABS):
            raise ValueError(error)
        return 'https://www.youtube.com/' + quote('/'.join(channel + ([] if suffix == ['featured'] else suffix)), safe='@/')
    except ValueError:
        raise ValueError(error) from None


def tool_path(name):
    if os.name != 'nt':
        return shutil.which(name)
    # WinGet installations may not be visible in the app's inherited PATH yet.
    import winreg
    system = Path(os.environ.get('ProgramFiles', r'C:\Program Files'))
    local = Path(os.environ['LOCALAPPDATA'])
    locations = [local / 'Microsoft/WinGet/Links', system / 'WinGet/Links']
    locations.extend(Path(part.strip('"')) for part in os.environ.get('PATH', '').split(os.pathsep) if part.strip())
    for hive, key in ((winreg.HKEY_CURRENT_USER, 'Environment'),
                      (winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')):
        try:
            with winreg.OpenKey(hive, key) as entry:
                value = winreg.QueryValueEx(entry, 'Path')[0]
            locations.extend(Path(os.path.expandvars(part.strip('"'))) for part in value.split(';') if part.strip())
        except OSError:
            continue
    for location in locations:
        candidate = location / f'{name}.exe'
        if candidate.is_absolute() and candidate.is_file():
            return str(candidate)
    return None


def download_tool_paths(local, root=None):
    root = APP_ROOT if root is None else root
    tools = {}
    for name in DOWNLOAD_TOOLS:
        executable = name + ('.exe' if os.name == 'nt' else '')
        candidates = [root / 'tools' / executable]
        if name == 'yt-dlp':
            candidates.insert(0, local / 'download-tools' / executable)
        tools[name] = next((str(path) for path in candidates if path.is_file()), None) or tool_path(name)
    if not tools['ffprobe'] and tools['ffmpeg']:
        sibling = Path(tools['ffmpeg']).with_name('ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        if sibling.is_file():
            tools['ffprobe'] = str(sibling)
    return tools


def update_bundled_ytdlp(process, local, engine, log):
    directory = local / 'download-tools'
    directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        stage = Path(temporary) / 'yt-dlp.exe'
        shutil.copyfile(engine, stage)
        code = process.run([str(stage), '--ignore-config', '--no-plugin-dirs', '--update'], log)
        if code or process.cancelled.is_set():
            return False
        version = []
        code = process.run([str(stage), '--ignore-config', '--no-plugin-dirs', '--version'], version.append)
        if code or process.cancelled.is_set() or not any(re.fullmatch(r'\d{4}\.\d{2}\.\d{2}(?:\.\d+)?', value) for value in version):
            return False
        stage.replace(directory / 'yt-dlp.exe')
        return True


def command_base(tools):
    return [tools['yt-dlp'], '--ignore-config', '--no-plugin-dirs', '--encoding', 'utf-8',
            '--socket-timeout', '25', '--retries', '3', '--extractor-retries', '2',
            '--no-js-runtimes', '--js-runtimes', 'deno:' + tools['deno']]


def scan_entries(output):
    entries = {}
    skipped = 0
    for item in output:
        key = item.get('id', '')
        if (not isinstance(key, str) or not VIDEO_ID.fullmatch(key) or
                item.get('availability') not in (None, 'public') or
                item.get('live_status') in ('is_upcoming', 'is_live') or
                item.get('title') in ('[Private video]', '[Deleted video]')):
            skipped += 1
        elif key not in entries:
            entries[key] = item.get('title') or key
    return entries, skipped


def transfer_args(tools, folder):
    return command_base(tools) + [
        '--no-playlist', '--no-abort-on-error', '--no-overwrites', '--continue',
        '--abort-on-unavailable-fragments', '--fragment-retries', '3', '--sleep-interval', '1',
        '--match-filters', PUBLIC_MEDIA, '--ffmpeg-location', tools['ffmpeg'], '--windows-filenames',
        '--trim-filenames', '160', '-P', str(folder), '-P', 'temp:' + str(folder / '.youtube-download-in-progress')]


def download_args(tools, folder, batch):
    return transfer_args(tools, folder) + [
        '-S', 'vcodec:h264,acodec:aac', '--merge-output-format', 'mp4/mkv', '--recode-video', 'mp4',
        '-o', '%(title).120B [%(id)s].%(ext)s',
        '--download-archive', str(folder / '.youtube-download-archive.txt'),
        '--progress', '--newline', '--progress-delta', '1',
        '--progress-template', 'download:Đang tải %(info.id)s · %(progress._percent_str)s · %(progress._speed_str)s',
        '--print', 'before_dl:MP4START:%(id)s',
        '--print', 'after_move:MP4DONE:%(id)s:%(filepath)j',
        '--batch-file', str(batch)]


class MediaProcess:
    def __init__(self):
        self.cancelled = threading.Event()
        self.on_progress = lambda key, state, detail: None
        self._lame_available = None
        self.caption_metadata = {}
        self.capture_captions = False

    def run(self, command, on_line, stop_when=None):
        if self.cancelled.is_set():
            return -1
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                              creationflags=FLAGS, start_new_session=os.name != 'nt') as process:
            def stop_process():
                while process.poll() is None:
                    if not self.cancelled.wait(.25) and not (stop_when and stop_when()):
                        continue
                    try:
                        if os.name == 'nt':
                            system = Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'
                            subprocess.run([str(system), '/PID', str(process.pid), '/T', '/F'], timeout=10,
                                           capture_output=True, creationflags=FLAGS)
                            if process.poll() is None:
                                process.terminate()
                        else:
                            os.killpg(process.pid, signal.SIGTERM)
                    except (OSError, subprocess.TimeoutExpired):
                        if process.poll() is None:
                            process.kill()
                    break

            threading.Thread(target=stop_process, daemon=True).start()
            for line in process.stdout:
                on_line(line.strip())
            return process.wait()

    def scan_catalog(self, tools, source, log):
        from media_library import build_catalog

        def read(url):
            results = []
            errors = []

            def line(text):
                if text.startswith('{'):
                    try:
                        results.append(json.loads(text))
                        return
                    except ValueError:
                        pass
                if text:
                    log(text)
                    errors.append(text.casefold())

            code = self.run(command_base(tools) + ['--flat-playlist', '--dump-single-json',
                            '--simulate', '--yes-playlist', '--', url], line)
            if not code and results:
                return results[-1]
            if url.endswith('/playlists') and any('does not have a playlists tab' in error for error in errors):
                return {}
            return None

        return build_catalog(source, read, log, self.cancelled.is_set)

    def download_one(self, tools, stage, key, height, log, reserve):
        if not VIDEO_ID.fullmatch(key):
            raise ValueError('Video ID không hợp lệ.')
        path = stage / f'{key}.mp4'
        with tempfile.TemporaryDirectory(prefix='youtube-mp4-') as temp:
            batch = Path(temp) / 'video.txt'
            batch.write_text(f'https://www.youtube.com/watch?v={key}\n', encoding='utf-8')
            args = download_args(tools, stage, batch) + ['--no-download-archive', '-o', f'{key}.%(ext)s']
            if height:
                args += ['-f', f'bv*[height<={height}]+ba/b[height<={height}]']
            code, error = self.run_transfer(args, stage, key, log, reserve)
        if self.cancelled.is_set():
            return None, 'Đã tạm dừng'
        if not code and path.is_file() and path.stat().st_size:
            return path, ''
        if any(word in error.lower() for word in ('private video', 'video unavailable', 'has been removed',
                                                  'does not pass filter', 'does not match filter', 'members-only')):
            log(error)
            return None, f'unavailable: {error}'
        return None, error or 'yt-dlp chưa tạo được tệp MP4.'

    def run_transfer(self, args, stage, key, log, reserve):
        end = args.index('--') if '--' in args else len(args)
        args[end:end] = ['--no-quiet', '--progress', '--newline', '--progress-delta', '1', '--progress-template',
                 'download:MP4PROGRESS:%(progress.{status,downloaded_bytes,total_bytes,total_bytes_estimate,speed,eta})j',
                 '--progress-template', 'postprocess:MP4PROCESS:%(progress.postprocessor)s']
        if self.capture_captions:
            args[end:end] = ['--no-simulate', '--print',
                'before_dl:CAPTIONMETA:%(.{id,language,availability,live_status,age_limit,subtitles,automatic_captions,http_headers})j']
        error = ''
        incomplete_captions = False

        def line(value):
            nonlocal error, incomplete_captions
            if value.startswith('CAPTIONMETA:'):
                try:
                    metadata = json.loads(value[len('CAPTIONMETA:'):])
                except ValueError:
                    return
                if isinstance(metadata, dict) and metadata.get('id') == key and not incomplete_captions:
                    if metadata.get('subtitles') or metadata.get('automatic_captions'):
                        self.caption_metadata = {**metadata, '_checked': time.monotonic()}
                return
            if value.startswith('MP4PROGRESS:'):
                try:
                    progress = json.loads(value[len('MP4PROGRESS:'):])
                except ValueError:
                    return
                if isinstance(progress, dict):
                    self.on_progress(key, 'downloading', progress)
                return
            if value.startswith('MP4PROCESS:'):
                if value[len('MP4PROCESS:'):].startswith(('Merger', 'VideoConvertor', 'VideoRemuxer', 'Fixup', 'ExtractAudio')):
                    self.on_progress(key, 'processing', None)
                return
            if value.startswith('ERROR:') or 'does not pass filter' in value or 'does not match filter' in value:
                error = value
            lowered = value.lower()
            if 'subtitl' in lowered and any(word in lowered for word in ('missing', 'skipped', 'po token', 'failed')):
                incomplete_captions = True
                self.caption_metadata = {}
            if value and not value.startswith(('MP4START:', 'MP4DONE:')):
                log(value)

        code, low_space = self.run_with_reserve(args, line, stage, reserve)
        if low_space or 'no space left' in error.lower() or 'not enough space' in error.lower():
            from media_library import LowSpace
            raise LowSpace()
        return code, error

    def run_with_reserve(self, args, line, stage, reserve):
        low_space = False

        def watch():
            nonlocal low_space
            try:
                low_space = shutil.disk_usage(stage).free < reserve
            except OSError:
                return False
            return low_space

        code = self.run(args, line, watch)
        return code, low_space

    def make_mp3(self, tools, stage, key, bitrate, mp4, log, reserve):
        from media_library import LowSpace

        if not VIDEO_ID.fullmatch(key):
            raise ValueError('Video ID không hợp lệ.')
        if self._lame_available is None:
            encoders = []
            if not self.run([tools['ffmpeg'], '-hide_banner', '-encoders'], encoders.append):
                self._lame_available = any('libmp3lame' in line.split() for line in encoders)
        if not self._lame_available:
            raise ValueError('FFmpeg cần bộ mã hóa libmp3lame để tạo MP3.')
        output = stage / f'{key}.mp3'
        if mp4:
            self.on_progress(key, 'processing', None)
            with tempfile.TemporaryDirectory(dir=stage) as temp:
                target = Path(temp) / 'audio.mp3'
                errors = []
                code, low_space = self.run_with_reserve([tools['ffmpeg'], '-nostdin', '-v', 'error', '-n',
                    '-protocol_whitelist', 'file,crypto,data', '-i', str(mp4), '-map', '0:a:0', '-vn',
                    '-c:a', 'libmp3lame', '-b:a', f'{bitrate}k', str(target)], errors.append, stage, reserve)
                if low_space or any('no space left' in line.lower() for line in errors):
                    raise LowSpace()
                if code or not target.is_file() or self.cancelled.is_set():
                    raise ValueError('Không tạo được MP3 từ MP4. ' + ' '.join(errors))
                target.replace(output)
        else:
            args = transfer_args(tools, stage) + ['-f', 'bestaudio/best', '-x', '--audio-format', 'mp3',
                '--audio-quality', f'{bitrate}K', '-o', f'{key}.%(ext)s']
            args += ['--', f'https://www.youtube.com/watch?v={key}']
            # yt-dlp parses options before the explicit end-of-options marker.
            code, error = self.run_transfer(args, stage, key, log, reserve)
            if code or not output.is_file():
                raise ValueError(error or 'yt-dlp chưa tạo được tệp MP3.')
        return output

    def verify_mp3(self, tools, path, expected_duration):
        lines = []
        code = self.run([tools['ffprobe'], '-v', 'error', '-protocol_whitelist', 'file,crypto,data',
                         '-show_entries', 'format=format_name,duration:stream=codec_type,codec_name,channels',
                         '-of', 'json', str(path)], lines.append)
        if code or not path.is_file() or not path.stat().st_size:
            return False
        try:
            data = json.loads('\n'.join(lines))
            duration = float(data['format']['duration'])
            return (data['format']['format_name'] == 'mp3' and 0 < duration < float('inf') and
                    any(stream.get('codec_type') == 'audio' and stream.get('codec_name') == 'mp3' and
                        stream.get('channels', 0) > 0 for stream in data['streams']) and
                    (not expected_duration or abs(duration - expected_duration) <= max(4, expected_duration * .03)))
        except (ValueError, KeyError, TypeError):
            return False

    def verify_mp4(self, tools, path, expected_duration):
        lines = []
        code = self.run([tools['ffprobe'], '-v', 'error', '-protocol_whitelist', 'file,crypto,data',
                         '-show_entries', 'format=format_name,duration:stream=codec_type,width,height,channels',
                         '-of', 'json', str(path)], lines.append)
        if code:
            return False
        try:
            data = json.loads('\n'.join(lines))
            duration = float(data['format']['duration'])
            video = any(stream['codec_type'] == 'video' and stream.get('width', 0) > 0
                        and stream.get('height', 0) > 0 for stream in data['streams'])
            audio = any(stream['codec_type'] == 'audio' and stream.get('channels', 0) > 0
                        for stream in data['streams'])
            return ('mp4' in data['format']['format_name'].split(',') and video and audio and duration > 0
                    and (not expected_duration or abs(expected_duration - duration) <= max(4, expected_duration * .03)))
        except (ValueError, KeyError, TypeError):
            return False

    def scan(self, tools, source, log):
        entries = []

        def line(text):
            if text.startswith('{'):
                try:
                    item = json.loads(text)
                except ValueError:
                    pass
                else:
                    if isinstance(item, dict):
                        entries.append(item)
                        if len(entries) % 50 == 0:
                            log(f'Đã đọc {len(entries)} mục…')
                        return
            if text:
                log(text)

        code = self.run(command_base(tools) + ['--flat-playlist', '--dump-json', '--simulate',
                        '--yes-playlist', '--', source], line)
        videos, skipped = scan_entries(entries)
        return code, videos, skipped

    def download(self, tools, folder, videos, log):
        archive = folder / '.youtube-download-archive.txt'
        prior = set(archive.read_text(encoding='utf-8').splitlines()) if archive.is_file() else set()
        completed = set()

        def line(text):
            if text.startswith('MP4DONE:'):
                try:
                    _, key, encoded = text.split(':', 2)
                    path = Path(json.loads(encoded))
                    if (key in videos and path.resolve().parent == folder.resolve() and
                            path.suffix.lower() == '.mp4' and path.is_file() and path.stat().st_size):
                        completed.add(key)
                        log(f'✓ {path.name}')
                        return
                except (ValueError, TypeError, OSError):
                    pass
            if text.startswith('MP4START:'):
                key = text.split(':', 1)[1]
                log(f'Bắt đầu: {videos.get(key, key)}')
            elif text:
                log(text)

        with tempfile.TemporaryDirectory(prefix='youtube-mp4-') as temp:
            batch = Path(temp) / 'videos.txt'
            batch.write_text(''.join(f'https://www.youtube.com/watch?v={key}\n' for key in videos), encoding='utf-8')
            code = self.run(download_args(tools, folder, batch), line)
        skipped = sum(f'youtube {key}' in prior for key in videos)
        return code, len(completed), skipped, len(videos) - len(completed) - skipped
