"""Public catalog, persistent download queue and on-disk MP4 library."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from media_download import LIST_ID, VIDEO_ID, scan_entries
from media_subtitles import CaptionLimit, choose_tracks, download_caption, language_code, read_metadata, validate_srt
from storage import atomic_write, fingerprint


QUALITIES = {'Tốt nhất': None, 'Tối đa 1080p': 1080, 'Tối đa 720p': 720, 'Tối đa 480p': 480}
FORMATS = ('mp4', 'mp3', 'srt')
BITRATES = (64, 128, 192, 256, 320)
RETRYABLE = ('failed', 'unavailable', 'no_subs', 'unknown_language', 'unverified')
MIB = 1024 ** 2
RESERVE = 256 * MIB


def safe_name(value, fallback, length=70):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .')[:length].rstrip(' .')
    if not value or re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?', value):
        return '_' + value if value else fallback
    return value


def build_catalog(source, scan, log, cancelled):
    """Read channel uploads and independently enumerate its public playlists."""
    url = urlsplit(source)
    is_playlist = url.path == '/playlist'
    is_video = url.path == '/watch'
    whole_channel = not (is_playlist or is_video) and url.path.split('/')[-1] not in ('videos', 'shorts', 'streams')
    initial = scan(source)
    if not initial:
        raise ValueError('Không lấy được danh sách nguồn. Xem nhật ký.')
    channel = initial.get('channel') or initial.get('uploader') or ('' if is_playlist or is_video else initial.get('title'))
    channel_title = channel or ('Playlist YouTube' if is_playlist else url.path.strip('/'))
    channel_id = initial.get('channel_id') or initial.get('uploader_id') or (None if is_playlist or is_video else initial.get('id'))
    channel_key = sha256(str(channel_id or source).encode()).hexdigest()[:8]
    videos, lists, unavailable, incomplete = {}, [], [], []

    def ingest(data, playlist_id=None):
        ids = []
        entries = data.get('entries') or ()
        if playlist_id is None:
            # Some yt-dlp versions represent channel tabs as nested playlists.
            entries = [leaf for item in entries for leaf in
                       (item['entries'] if isinstance(item, dict) and isinstance(item.get('entries'), list) else (item,))]
        for position, item in enumerate(entries, 1):
            if not isinstance(item, dict) or not scan_entries([item])[0]:
                unavailable.append({'list': data.get('title') or source, 'position': position,
                                    'title': (item or {}).get('title', '') if isinstance(item, dict) else ''})
                continue
            key = item['id']
            if key not in videos:
                duration = item.get('duration')
                duration = duration if isinstance(duration, (int, float)) and math.isfinite(duration) and duration > 0 else None
                videos[key] = {'title': item.get('title') or key, 'duration': duration}
            ids.append([key, position])
        if playlist_id is not None:
            lists.append({'id': playlist_id, 'name': data.get('title') or playlist_id, 'entries': ids})

    if is_playlist:
        ingest(initial, parse_qs(url.query)['list'][0])
    elif is_video:
        ingest(dict(entries=[initial], title=initial.get('title')))
    else:
        ingest(initial)
    if whole_channel and not cancelled():
        log('Đang đọc tab Playlist công khai…')
        listing = scan(source + '/playlists')
        if listing is None:
            incomplete.append('Không đọc được tab playlist')
        elif listing:
            ids = dict.fromkeys(item['id'] for item in listing.get('entries', [])
                                if isinstance(item, dict) and isinstance(item.get('id'), str)
                                and LIST_ID.fullmatch(item['id']) and not VIDEO_ID.fullmatch(item['id'])
                                and item.get('availability') in (None, 'public'))
            for index, key in enumerate(ids, 1):
                if cancelled():
                    break
                log(f'Quét playlist {index}/{len(ids)}…')
                data = scan(f'https://www.youtube.com/playlist?list={key}')
                if not data:
                    incomplete.append(f'Không đọc được playlist {key}')
                else:
                    ingest(data, key)
    return dict(source=source, channel=channel_title, channel_key=channel_key, videos=videos,
                playlists=lists, unavailable=unavailable, incomplete=incomplete,
                scanned_at=datetime.now(timezone.utc).isoformat())


def estimate_bytes(videos, quality, audio_bitrate=None):
    """Rough estimate only. A separate free-space guard runs during each download."""
    bitrate = 0 if quality is None else {480: 1_700_000, 720: 3_200_000, 1080: 6_000_000, None: 10_000_000}[QUALITIES[quality]]
    bitrate += (audio_bitrate or 0) * 1000
    known = sum(int(item['duration'] * bitrate / 8) for item in videos if item['duration'])
    unknown = sum(bool(bitrate and not item['duration']) for item in videos)
    return known, unknown


class DownloadLibrary:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        self.data_dir = self.inside('.youtube-library')
        self.index_path = self.inside('.youtube-library/index.json')
        self.records = json.loads(self.index_path.read_text(encoding='utf-8')) if self.index_path.exists() else {}
        self.products_path = self.inside('.youtube-library/products.json')
        self.products = (json.loads(self.products_path.read_text(encoding='utf-8')) if self.products_path.exists()
                         else {'files': {}, 'captions': {}})

    def inside(self, name):
        path = self.root / name
        if not path.resolve().is_relative_to(self.root):
            raise ValueError('Đường dẫn thư viện nằm ngoài thư mục lưu.')
        return path

    def save(self):
        self.data_dir.mkdir(exist_ok=True)
        atomic_write(self.index_path, json.dumps(self.records, ensure_ascii=False).encode('utf-8'))

    def file(self, key, suffix='.mp4'):
        if not VIDEO_ID.fullmatch(key) or not re.fullmatch(r'(?:\.[a-z0-9-]+){1,3}', suffix):
            raise ValueError('Video ID không hợp lệ trong thư viện.')
        return self.inside(f'.youtube-library/{suffix.rsplit(".", 1)[-1]}/{key}{suffix}')

    def status(self, key, verify=False, suffix='.mp4'):
        record = self.product_record(key, suffix)
        if not record:
            return 'missing'
        file = self.file(key, suffix)
        try:
            size = file.stat().st_size
            if not size or size != record['size']:
                return 'damaged'
            if verify and fingerprint(file) != record['sha256']:
                return 'damaged'
            return 'ready'
        except OSError:
            return 'missing'

    def video_suffix(self, key, quality):
        previous = self.records.get(key, {}).get('quality')
        if previous is None or previous == quality:
            return '.mp4'
        return f'.{QUALITIES[quality] or "best"}.mp4'

    def product_record(self, key, suffix):
        return self.records.get(key) if suffix == '.mp4' else self.products['files'].get(key, {}).get(suffix)

    def save_products(self):
        self.data_dir.mkdir(exist_ok=True)
        atomic_write(self.products_path, json.dumps(self.products, ensure_ascii=False).encode('utf-8'))

    def register(self, key, candidate, suffix='.mp4', **metadata):
        final = self.file(key, suffix)
        final.parent.mkdir(parents=True, exist_ok=True)
        digest = fingerprint(candidate)
        size = candidate.stat().st_size
        if candidate != final:
            if final.exists():
                self.preserve(final)
            candidate.replace(final)
        record = {'size': size, 'sha256': digest, **metadata}
        if suffix == '.mp4':
            self.records[key] = record
            self.save()
        else:
            self.products['files'].setdefault(key, {})[suffix] = record
            self.save_products()

    def preserve(self, file):
        backup = file.with_suffix('.backup')
        counter = 1
        while backup.exists():
            backup = file.with_suffix(f'.{counter}.backup')
            counter += 1
        file.rename(backup)

    def places(self, catalog, key, suffix='.mp4'):
        video = catalog['videos'][key]
        channel = f"{safe_name(catalog['channel'], 'Kênh')} [{catalog['channel_key']}]"
        suffix = f" {safe_name(video['title'], key, 95)} [{key}]{suffix}"
        matches = []
        for playlist in catalog['playlists']:
            label = f"{safe_name(playlist['name'], 'Playlist')} [{playlist['id']}]"
            for item, position in playlist['entries']:
                if item == key:
                    matches.append(self.inside(Path(channel) / label / f'{position:05d}{suffix}'))
        return matches or [self.inside(Path(channel) / 'Ngoài playlist' / suffix.lstrip())]

    def legacy_files(self):
        archive = self.root / '.youtube-download-archive.txt'
        if not archive.is_file():
            return {}
        recorded = set(archive.read_text(encoding='utf-8').splitlines())
        matches = {}
        for file in self.root.glob('*.mp4'):
            match = re.search(r'\[([A-Za-z0-9_-]{11})\]\.mp4$', file.name)
            if match and f'youtube {match[1]}' in recorded and file.is_file() and not file.is_symlink():
                matches.setdefault(match[1], file)
        return matches

    def adopt(self, key, file):
        final = self.file(key)
        final.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(file, final)
        except OSError:
            # Without a hard link, use the usual download path. Never move the legacy file.
            return False
        self.register(key, final)
        return True

    def materialize(self, catalog, key, suffix='.mp4'):
        source = self.file(key, suffix)
        locations = self.places(catalog, key, suffix)
        record = self.product_record(key, suffix)
        for path in locations:
            if path.exists():
                if path.samefile(source) or (path.stat().st_size == source.stat().st_size
                                              and fingerprint(path) == record['sha256']):
                    continue
                # Retain conflicting local data when rebuilding a managed view.
                self.preserve(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, path)
            except OSError:
                if shutil.disk_usage(path.parent).free < source.stat().st_size + RESERVE:
                    raise LowSpace()
                with tempfile.TemporaryDirectory(dir=path.parent) as temp:
                    staged = Path(temp) / 'copy'
                    with source.open('rb') as src, staged.open('xb') as output:
                        shutil.copyfileobj(src, output, 8 * MIB)
                    staged.replace(path)


def mp3_suffix(bitrate):
    return '.mp3' if bitrate == 128 else f'.{bitrate}k.mp3'


def caption_suffix(track):
    label = track['language'] + ('.auto' if track['source'] == 'asr' else '')
    return f'.{label}.srt'


def outputs_for(job, key):
    if key not in job['queue']:
        return {}
    if 'outputs' in job:
        return job['outputs'][key]
    return {'mp4': {'state': job['queue'][key], 'error': job['errors'].get(key, ''),
                    'at': job.get('finished', {}).get(key, '')}}


def output_total(outputs):
    states = [output['state'] for output in outputs.values()]
    for state in ('pending', 'failed', 'unverified', 'unknown_language', 'unavailable', 'no_subs', 'done'):
        if state in states:
            return state
    return 'existing'


class LowSpace(RuntimeError):
    pass


class DownloadJob:
    """One explicit job with a durable ordered list and per-video outcomes."""
    def __init__(self, path):
        self.path = Path(path)
        self.history = self.path.with_name(self.path.stem + '-history')

    def read(self):
        if not self.path.exists():
            return None
        job = json.loads(self.path.read_text(encoding='utf-8'))
        job.setdefault('id', 'legacy')
        job.setdefault('created_at', datetime.fromtimestamp(self.path.stat().st_mtime, timezone.utc).isoformat())
        return job

    def save(self, job):
        atomic_write(self.path, json.dumps(job, ensure_ascii=False).encode('utf-8'))

    def start(self, destination, catalog, ids, quality, formats=('mp4',), bitrate=128,
              subtitle='original', allow_auto=True):
        if not formats or any(fmt not in FORMATS for fmt in formats) or bitrate not in BITRATES:
            raise ValueError('Chọn định dạng và chất lượng tải hợp lệ.')
        if subtitle not in ('original', 'official') and not language_code(subtitle):
            raise ValueError('Mã ngôn ngữ phụ đề không hợp lệ.')
        previous = self.read()
        if previous:
            self.history.mkdir(exist_ok=True)
            atomic_write(self.history / f"{previous['id']}.json", json.dumps(previous, ensure_ascii=False).encode('utf-8'))
        job = dict(folder=str(destination), catalog=catalog, quality=quality,
                   queue=dict.fromkeys(ids, 'pending'), errors={}, finished={}, cancelled=False,
                   id=uuid4().hex, created_at=datetime.now(timezone.utc).isoformat())
        job.update(formats=list(formats), bitrate=bitrate, subtitle=subtitle, allow_auto=allow_auto,
                   outputs={key: {fmt: {'state': 'pending'} for fmt in formats} for key in job['queue']})
        if previous and previous.get('caption_retry_at'):
            job['caption_retry_at'] = previous['caption_retry_at']
        self.save(job)
        return job

    def saved_runs(self, current):
        runs = [current] if current else []
        for path in self.history.glob('*.json'):
            if current and path.stem == current['id']:
                continue
            runs.append(json.loads(path.read_text(encoding='utf-8')))
        return sorted(runs, key=lambda job: job['created_at'], reverse=True)

    def record(self, job, key, notify):
        timestamp = datetime.now(timezone.utc).isoformat()
        job.setdefault('finished', {})[key] = timestamp
        self.save(job)
        notify(key, job['queue'][key], (job['errors'].get(key, ''), timestamp))

    def retry(self, job, selected):
        if 'outputs' not in job and 'mp4' not in selected:
            return
        for key, state in job['queue'].items():
            outputs = outputs_for(job, key)
            for fmt, result in outputs.items():
                if fmt in selected and result['state'] in RETRYABLE:
                    result['state'] = 'pending'
                    result.pop('at', None)
            if 'pending' in (output['state'] for output in outputs.values()):
                job['queue'][key] = 'pending'
                job.get('finished', {}).pop(key, None)
        self.save(job)

    def mp4_source(self, library, key, process, tools, duration, legacy):
        if library.status(key, verify=True) == 'ready':
            return library.file(key)
        if not library.product_record(key, '.mp4') and (orphan := library.file(key)).is_file():
            if process.verify_mp4(tools, orphan, duration):
                library.register(key, orphan)
                return orphan
        for suffix in library.products['files'].get(key, {}):
            if suffix.endswith('.mp4') and library.status(key, verify=True, suffix=suffix) == 'ready':
                return library.file(key, suffix)
        if key in legacy and process.verify_mp4(tools, legacy[key], duration):
            return legacy[key]
        return None

    def run_mp4(self, job, library, key, process, tools, log, notify, legacy):
        duration = job['catalog']['videos'][key]['duration']
        suffix = library.video_suffix(key, job['quality'])
        final = library.file(key, suffix)
        existing = library.status(key, verify=True, suffix=suffix) == 'ready'
        if not existing and not library.product_record(key, suffix) and final.is_file() and process.verify_mp4(tools, final, duration):
            library.register(key, final, suffix)
            existing = True
        if process.cancelled.is_set():
            return 'pending', ''
        if not existing and suffix == '.mp4' and key in legacy and not final.exists() and process.verify_mp4(tools, legacy[key], duration):
            existing = library.adopt(key, legacy[key])
        if not existing:
            if shutil.disk_usage(library.root).free <= RESERVE:
                raise LowSpace()
            height = QUALITIES[job['quality']]
            stage = library.inside(f'.youtube-library/work/{key}-{height or "best"}')
            stage.mkdir(parents=True, exist_ok=True)
            candidate, reason = process.download_one(tools, stage, key, height, log, RESERVE)
            if process.cancelled.is_set():
                return 'pending', ''
            if not candidate:
                return ('unavailable' if reason.partition(':')[0] == 'unavailable' else 'failed'), reason
            notify(key, 'verifying', None)
            valid = process.verify_mp4(tools, candidate, duration)
            if process.cancelled.is_set():
                return 'pending', ''
            if not valid:
                library.preserve(candidate)
                raise ValueError('MP4 không qua kiểm tra hình, tiếng hoặc thời lượng.')
            library.register(key, candidate, suffix, quality=job['quality'])
        if process.cancelled.is_set():
            return 'pending', ''
        notify(key, 'saving', None)
        library.materialize(job['catalog'], key, suffix)
        return ('existing' if existing else 'done'), ''

    def run_mp3(self, job, library, key, process, tools, log, notify, legacy):
        bitrate = job['bitrate']
        suffix = mp3_suffix(bitrate)
        existing = library.status(key, verify=True, suffix=suffix) == 'ready'
        if not existing:
            duration = job['catalog']['videos'][key]['duration']
            candidate = library.file(key, suffix)
            if library.product_record(key, suffix) or not candidate.is_file() or not process.verify_mp3(tools, candidate, duration):
                stage = library.inside(f'.youtube-library/work/{key}-mp3-{bitrate}')
                stage.mkdir(parents=True, exist_ok=True)
                staged = stage / f'{key}.mp3'
                if not staged.is_file() or not process.verify_mp3(tools, staged, duration):
                    if shutil.disk_usage(library.root).free <= RESERVE:
                        raise LowSpace()
                    if staged.exists():
                        library.preserve(staged)
                    mp4 = self.mp4_source(library, key, process, tools, duration, legacy)
                    if process.cancelled.is_set():
                        return 'pending', ''
                    staged = process.make_mp3(tools, stage, key, bitrate, mp4, log, RESERVE)
                candidate = staged
            if process.cancelled.is_set():
                return 'pending', ''
            notify(key, 'verifying', None)
            if not process.verify_mp3(tools, candidate, duration):
                if not process.cancelled.is_set():
                    library.preserve(candidate)
                    raise ValueError('MP3 không qua kiểm tra codec âm thanh hoặc thời lượng.')
                return 'pending', ''
            library.register(key, candidate, suffix, bitrate=bitrate)
        if process.cancelled.is_set():
            return 'pending', ''
        notify(key, 'saving', None)
        library.materialize(job['catalog'], key, suffix)
        return ('existing' if existing else 'done'), ''

    def run_srt(self, job, library, key, process, tools, log, notify):
        preference, allow_auto = job['subtitle'], job['allow_auto']
        selection = f'{key}:{preference}:{int(allow_auto)}'
        manifest = library.products['captions']
        saved = manifest.get(selection, {})
        saved_tracks = saved.get('tracks', [])
        if (saved_tracks and datetime.now(timezone.utc).timestamp() - saved['checked'] < 86400 and
                all(library.status(key, verify=True, suffix=caption_suffix(track)) == 'ready' for track in saved_tracks)):
            for track in saved_tracks:
                if process.cancelled.is_set():
                    return 'pending', ''
                library.materialize(job['catalog'], key, caption_suffix(track))
            job['outputs'][key]['srt']['tracks'] = [{**track, 'state': 'existing'} for track in saved_tracks]
            return 'existing', ''

        try:
            info = read_metadata(process, tools, key, log)
        except ValueError as error:
            return 'unverified', str(error)
        if process.cancelled.is_set():
            return 'pending', ''
        tracks, empty_state = choose_tracks(info, preference, allow_auto)
        if not tracks:
            if info.get('_captions_incomplete'):
                return 'unverified', 'YouTube chưa trả đủ thông tin phụ đề. Thử lại sau.'
            reason = ('Chưa xác định được ngôn ngữ gốc từ dữ liệu YouTube.' if empty_state == 'unknown_language'
                      else 'Không có phụ đề lời thoại phù hợp với thiết lập đã chọn.')
            return empty_state, reason
        selected = [{name: track[name] for name in ('language', 'source')} for track in tracks]
        partial = info.get('_captions_incomplete') and preference == 'official'
        if not partial:
            manifest[selection] = {'tracks': selected, 'checked': datetime.now(timezone.utc).timestamp()}
            library.save_products()
        results = [{**track, 'state': 'pending'} for track in selected]
        job['outputs'][key]['srt']['tracks'] = results
        for track, result in zip(tracks, results):
            if process.cancelled.is_set():
                return 'pending', ''
            suffix = caption_suffix(track)
            try:
                existing = library.status(key, verify=True, suffix=suffix) == 'ready'
                if not existing:
                    final = library.file(key, suffix)
                    if not library.product_record(key, suffix) and validate_srt(final):
                        library.register(key, final, suffix, language=track['language'], source=track['source'])
                    else:
                        if shutil.disk_usage(library.root).free <= RESERVE:
                            raise LowSpace()
                        parent = library.inside(f'.youtube-library/work/{key}-srt')
                        parent.mkdir(parents=True, exist_ok=True)
                        with tempfile.TemporaryDirectory(dir=parent) as temp:
                            candidate = download_caption(process, tools, track, Path(temp), key, log)
                            if process.cancelled.is_set():
                                return 'pending', ''
                            library.register(key, candidate, suffix, language=track['language'], source=track['source'])
                notify(key, 'saving', None)
                library.materialize(job['catalog'], key, suffix)
                result['state'] = 'existing' if existing else 'done'
            except (OSError, ValueError) as error:
                if getattr(error, 'errno', None) == 28 or getattr(error, 'winerror', None) == 112:
                    raise LowSpace() from error
                result.update(state='failed', error=str(error))
            result['at'] = datetime.now(timezone.utc).isoformat()
            self.save(job)
        if any(result['state'] == 'failed' for result in results):
            return 'failed', 'Một hoặc nhiều track chưa tải được. Xem chi tiết phụ đề.'
        if partial:
            return 'unverified', 'YouTube chưa trả đầy đủ danh sách phụ đề chính thức.'
        return output_total(dict(enumerate(results))), ''

    def run(self, job, process, tools, log, notify=lambda key, state, detail: None, selected=FORMATS):
        if not Path(job['folder']).is_dir():
            raise ValueError('Không tìm thấy thư mục lưu. Kiểm tra ổ đĩa rồi bấm Tiếp tục.')
        if 'outputs' not in job:
            migrated = {key: outputs_for(job, key) for key in job['queue']}
            job['outputs'] = migrated
            job['formats'] = ['mp4']
        job['pause_reason'] = 'interrupted'
        self.save(job)
        library = DownloadLibrary(job['folder'])
        catalog = job['catalog']
        legacy = library.legacy_files() if any(fmt in job['formats'] for fmt in ('mp4', 'mp3')) else {}
        until = job.get('caption_retry_at')
        caption_limited = bool(until and datetime.fromisoformat(until) > datetime.now(timezone.utc))
        if not caption_limited:
            job.pop('caption_retry_at', None)
        for key, state in job['queue'].items():
            if process.cancelled.is_set():
                break
            if state != 'pending':
                continue
            outputs = job['outputs'][key]
            process.capture_captions = not caption_limited and outputs.get('srt', {}).get('state') == 'pending'
            for fmt in FORMATS:
                if fmt not in selected or fmt not in outputs or outputs[fmt]['state'] != 'pending' or fmt == 'srt' and caption_limited:
                    continue
                result = outputs[fmt]
                notify(key, 'format', fmt)
                notify(key, 'preparing', None)
                log(f"{fmt.upper()} · {catalog['videos'][key]['title']}")
                try:
                    if fmt == 'srt':
                        state, reason = self.run_srt(job, library, key, process, tools, log, notify)
                    else:
                        run_media = self.run_mp4 if fmt == 'mp4' else self.run_mp3
                        state, reason = run_media(job, library, key, process, tools, log, notify, legacy)
                except CaptionLimit as limit:
                    caption_limited = True
                    job['caption_retry_at'] = limit.until.isoformat()
                    result['error'] = str(limit)
                    self.save(job)
                    notify(key, 'caption_wait', job['caption_retry_at'])
                    log(str(limit))
                    continue
                except (ValueError, OSError, LowSpace) as error:
                    if (isinstance(error, LowSpace) or getattr(error, 'errno', None) == 28 or
                            getattr(error, 'winerror', None) == 112):
                        job['pause_reason'] = 'space'
                        log('Tạm dừng vì không đủ chỗ trống. Dọn ổ đĩa rồi bấm Tiếp tục.')
                        break
                    state, reason = 'failed', str(error)
                if process.cancelled.is_set() and state != 'done' and state != 'existing':
                    break
                result.update(state=state, error=reason, at=datetime.now(timezone.utc).isoformat())
                job['queue'][key] = output_total(outputs)
                self.save(job)
                # Copy nested tracks so the worker does not mutate the UI queue's snapshot.
                notify(key, 'product', (fmt, json.loads(json.dumps(result))))
                if process.cancelled.is_set():
                    break
            if job['queue'][key] != 'pending':
                reasons = [f"{fmt.upper()} · {result['error']}" for fmt, result in outputs.items() if result.get('error')]
                if reasons:
                    job['errors'][key] = '\n'.join(reasons)
                else:
                    job['errors'].pop(key, None)
                self.record(job, key, notify)
            if job['pause_reason'] == 'space':
                break
        if job['pause_reason'] != 'space':
            job['pause_reason'] = ''
            if 'pending' in job['queue'].values():
                job['pause_reason'] = 'paused' if process.cancelled.is_set() else 'caption_limit' if caption_limited else ''
        self.save(job)
        return job
