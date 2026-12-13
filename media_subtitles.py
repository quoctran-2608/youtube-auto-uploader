"""Select public YouTube caption tracks from yt-dlp metadata and write verified SRT."""

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from media_download import PUBLIC_MEDIA, VIDEO_ID, command_base


LANGUAGE = re.compile(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*')
CAPTION_LIMIT = 16 * 1024 * 1024
TIMESTAMP = re.compile(r'(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})')
TIMING_LINE = re.compile(fr'\s*(?P<start>{TIMESTAMP.pattern})\s*-->\s*(?P<end>{TIMESTAMP.pattern})(?:\s+[XY][12]:\d+)*\s*')


class CaptionLimit(RuntimeError):
    def __init__(self, until):
        super().__init__('YouTube giới hạn tải phụ đề (HTTP 429).')
        self.until = until


def language_code(value):
    if not isinstance(value, str):
        return ''
    value = value.strip().lower().replace('_', '-')
    return value if LANGUAGE.fullmatch(value) and value not in ('und', 'zxx', 'live-chat') else ''


def caption_url(value):
    try:
        url = urlsplit(value)
    except ValueError:
        return False
    return (url.scheme == 'https' and url.netloc in ('www.youtube.com', 'youtube.com', 'm.youtube.com')
            and url.path in ('/api/timedtext', '/timedtext'))


def choose_tracks(info, preference, allow_auto):
    """Return (tracks, status). The output retains one official/ASR track per language."""
    manual, automatic, original = {}, {}, set()
    for field, source, tracks in (('subtitles', 'official', manual), ('automatic_captions', 'asr', automatic)):
        for name, options in (info.get(field) or {}).items():
            if name in ('live_chat', 'live_chat_replay') or not isinstance(options, list):
                continue
            for option in options:
                if not isinstance(option, dict):
                    continue
                url = option.get('url')
                if not isinstance(url, str) or not caption_url(url):
                    continue
                query = parse_qs(urlsplit(url).query, keep_blank_values=True)
                if any(query.get('tlang', ())):
                    continue
                label = language_code(name.removesuffix('-orig'))
                lang = language_code(query.get('lang', [''])[-1]) or label
                asr = 'asr' in query.get('kind', ())
                if not lang or (source == 'asr' and not asr and not name.endswith('-orig')) or (source == 'official' and asr):
                    continue
                if source == 'asr' and name.endswith('-orig') and lang == label:
                    original.add(lang)
                # The URL must describe the requested language, not a mislabeled translated track.
                if label != lang and (not label or label.split('-')[0] != lang.split('-')[0]):
                    continue
                fmt = option.get('ext')
                if fmt not in ('srt', 'vtt'):
                    continue
                choices = tracks.setdefault(lang, {})
                choices.setdefault(fmt, {'language': lang, 'source': source, 'url': url, 'ext': fmt,
                                         'headers': option.get('http_headers') or info.get('http_headers') or {}})

    if preference == 'official':
        selected = [manual[lang] for lang in sorted(manual)]
    else:
        if preference == 'original':
            target = language_code(info.get('language'))
            audio_languages = {language_code(item.get('language')) for item in (info.get('formats') or [])
                               if item.get('acodec') not in (None, 'none')} - {''}
            if not target and len(original) == 1:
                target = next(iter(original))
            if not target and len(audio_languages) == 1:
                target = next(iter(audio_languages))
            if not target and (manual or automatic):
                return [], 'unknown_language'
        else:
            target = preference
        selected = []
        for tracks in (manual, automatic if allow_auto else {}):
            languages = [lang for lang in tracks if lang == target or lang.startswith(target + '-')]
            if languages:
                selected = [tracks[min(languages, key=lambda lang: (lang != target, len(lang), lang))]]
                break
    tracks = []
    for options in selected:
        representations = [options[ext] for ext in ('srt', 'vtt') if ext in options]
        tracks.append({**representations[0], 'alternatives': representations[1:]})
    return tracks, 'no_subs'


def read_metadata(process, tools, key, log):
    if not VIDEO_ID.fullmatch(key):
        raise ValueError('Video ID không hợp lệ.')
    if (process.caption_metadata.get('id') == key and
            time.monotonic() - process.caption_metadata.get('_checked', -300) < 300):
        return process.caption_metadata
    info = {}
    lines = []

    def line(value):
        if value.startswith('{'):
            try:
                info.update(json.loads(value))
                return
            except (ValueError, TypeError):
                pass
        lines.append(value)

    code = process.run(command_base(tools) + ['--retries', '0', '--extractor-retries', '0',
        '--no-playlist', '--skip-download', '--ignore-no-formats-error', '--dump-single-json',
        '--extractor-args', 'youtube:skip=translated_subs', '--match-filters', PUBLIC_MEDIA,
        '--', f'https://www.youtube.com/watch?v={key}'], line)
    if process.cancelled.is_set():
        return {}
    if any(re.search(r'\b(?:HTTP Error |status code )429\b', line, re.I) for line in lines):
        raise CaptionLimit(datetime.now(timezone.utc) + timedelta(minutes=5))
    if (code or info.get('id') != key or info.get('availability') not in (None, 'public') or
            info.get('live_status') in ('is_live', 'is_upcoming') or info.get('age_limit', 0) and info['age_limit'] >= 18):
        # Keep transport/access errors distinct from an empty caption list.
        explanation = next((line for line in reversed(lines) if line.startswith('ERROR:')), '')
        raise ValueError('Chưa lấy được thông tin phụ đề. ' + explanation)
    info['_captions_incomplete'] = any('subtitl' in line.casefold() and
        any(word in line.casefold() for word in ('missing', 'skipped', 'po token', 'failed')) for line in lines)
    if info['_captions_incomplete']:
        log('YouTube chưa cung cấp đầy đủ danh sách phụ đề cho video này.')
    process.caption_metadata = {**info, '_checked': time.monotonic()}
    return info


def validate_srt(path):
    try:
        if not 0 < path.stat().st_size <= CAPTION_LIMIT:
            return False
        text = path.read_text(encoding='utf-8-sig').strip()
    except (OSError, UnicodeError):
        return False
    if not text or '\x00' in text or re.search(r'<(?:!doctype|html\b|head\b|body\b)', text, re.I):
        return False
    for block in re.split(r'\n[ \t]*\n+', text):
        lines = block.splitlines()
        if len(lines) < 3 or not re.fullmatch(r'[0-9]+', lines[0].strip()) or not any(line.strip() for line in lines[2:]):
            return False
        timing = TIMING_LINE.fullmatch(lines[1])
        if not timing:
            return False
        start, end = (tuple(map(int, TIMESTAMP.fullmatch(timing[name]).groups())) for name in ('start', 'end'))
        if end <= start:
            return False
    return True


def retry_time(header, now, delay):
    if header:
        try:
            if header.strip().isdigit():
                return now + timedelta(seconds=int(header))
            timestamp = parsedate_to_datetime(header)
            return max(now, timestamp.replace(tzinfo=timestamp.tzinfo or timezone.utc))
        except (ValueError, TypeError, OverflowError):
            pass
    return now + timedelta(seconds=delay)


class CaptionRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not caption_url(newurl):
            raise ValueError('YouTube chuyển hướng ngoài địa chỉ phụ đề công khai.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_track(process, tools, track, stage, key, log):
    if not caption_url(track['url']):
        raise ValueError('Địa chỉ phụ đề không hợp lệ.')
    opener = build_opener(CaptionRedirect())
    headers = {name: value for name, value in track['headers'].items()
               if name.lower() in ('user-agent', 'accept', 'accept-language', 'referer', 'origin')}
    request = Request(track['url'], headers=headers)
    source = stage / ('caption.' + track['ext'])
    output = stage / 'caption.srt'
    for attempt in range(2):
        if process.cancelled.wait(1):
            return None
        process.on_progress(key, 'downloading', {})
        try:
            with opener.open(request, timeout=20) as response, source.open('wb') as file:
                received = 0
                while not process.cancelled.is_set():
                    data = response.read(65536)
                    if not data:
                        break
                    received += len(data)
                    if received > CAPTION_LIMIT:
                        raise ValueError('Phụ đề vượt dung lượng cho phép.')
                    file.write(data)
            break
        except HTTPError as error:
            if error.code != 429:
                error.close()
                raise ValueError(f'YouTube trả HTTP {error.code} khi tải phụ đề.') from None
            retry_after = error.headers.get('Retry-After')
            error.close()
            now = datetime.now(timezone.utc)
            until = retry_time(retry_after, now, 4 if attempt == 0 else 300)
            if attempt or until - now > timedelta(seconds=10):
                raise CaptionLimit(max(until, now + timedelta(minutes=1))) from None
            log('YouTube giới hạn tải phụ đề. Đợi rồi thử thêm một lần.')
            if process.cancelled.wait(max(1, (until - now).total_seconds())):
                return None
        except (URLError, TimeoutError) as error:
            raise ValueError('Kết nối bị gián đoạn khi tải phụ đề.') from error
    if process.cancelled.is_set():
        return None
    if track['ext'] != 'srt':
        process.on_progress(key, 'processing', None)
        errors = []
        code = process.run([tools['ffmpeg'], '-nostdin', '-v', 'error', '-y', '-protocol_whitelist', 'file,crypto,data',
                            '-i', str(source), '-f', 'srt', str(output)], errors.append)
        if code:
            raise ValueError('Không chuyển được track phụ đề sang SRT. ' + ' '.join(errors))
    return output


def download_caption(process, tools, track, stage, key, log):
    last_error = ''
    for candidate in (track, *track['alternatives']):
        try:
            path = fetch_track(process, tools, candidate, stage, key, log)
        except ValueError as error:
            last_error = str(error)
            continue
        if process.cancelled.is_set():
            return None
        process.on_progress(key, 'verifying', None)
        if path is not None and validate_srt(path):
            return path
        last_error = 'Track trả về rỗng hoặc không qua kiểm tra SRT.'
    raise ValueError(last_error)
