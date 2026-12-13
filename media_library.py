"""Public catalog, persistent download queue and on-disk MP4 library."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from media_download import LIST_ID, VIDEO_ID, scan_entries
from storage import atomic_write, fingerprint


QUALITIES = {'Tốt nhất': None, 'Tối đa 1080p': 1080, 'Tối đa 720p': 720, 'Tối đa 480p': 480}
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
    whole_channel = not is_playlist and url.path.split('/')[-1] not in ('videos', 'shorts', 'streams')
    initial = scan(source)
    if not initial:
        raise ValueError('Không lấy được danh sách nguồn. Xem nhật ký.')
    channel = initial.get('channel') or initial.get('uploader') or ('' if is_playlist else initial.get('title'))
    channel_title = channel or ('Playlist YouTube' if is_playlist else url.path.strip('/'))
    channel_id = initial.get('channel_id') or initial.get('uploader_id') or (None if is_playlist else initial.get('id'))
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


def estimate_bytes(videos, quality):
    """Rough estimate only. A separate free-space guard runs during each download."""
    bitrate = {480: 1_700_000, 720: 3_200_000, 1080: 6_000_000, None: 10_000_000}[QUALITIES[quality]]
    known = sum(int(item['duration'] * bitrate / 8) for item in videos if item['duration'])
    unknown = sum(not item['duration'] for item in videos)
    return known, unknown


class DownloadLibrary:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        self.data_dir = self.inside('.youtube-library')
        self.index_path = self.inside('.youtube-library/index.json')
        self.records = json.loads(self.index_path.read_text(encoding='utf-8')) if self.index_path.exists() else {}

    def inside(self, name):
        path = self.root / name
        if not path.resolve().is_relative_to(self.root):
            raise ValueError('Đường dẫn thư viện nằm ngoài thư mục lưu.')
        return path

    def save(self):
        self.data_dir.mkdir(exist_ok=True)
        atomic_write(self.index_path, json.dumps(self.records, ensure_ascii=False).encode('utf-8'))

    def file(self, key):
        if not VIDEO_ID.fullmatch(key):
            raise ValueError('Video ID không hợp lệ trong thư viện.')
        return self.inside(f'.youtube-library/mp4/{key}.mp4')

    def status(self, key, verify=False):
        if key not in self.records:
            return 'missing'
        file = self.file(key)
        try:
            size = file.stat().st_size
            if not size or size != self.records[key]['size']:
                return 'damaged'
            if verify and fingerprint(file) != self.records[key]['sha256']:
                return 'damaged'
            return 'ready'
        except OSError:
            return 'missing'

    def register(self, key, candidate):
        final = self.file(key)
        final.parent.mkdir(parents=True, exist_ok=True)
        digest = fingerprint(candidate)
        size = candidate.stat().st_size
        if candidate != final:
            if final.exists():
                self.preserve(final)
            candidate.replace(final)
        self.records[key] = {'size': size, 'sha256': digest}
        self.save()

    def preserve(self, file):
        backup = file.with_suffix('.backup')
        counter = 1
        while backup.exists():
            backup = file.with_suffix(f'.{counter}.backup')
            counter += 1
        file.rename(backup)

    def places(self, catalog, key):
        video = catalog['videos'][key]
        channel = f"{safe_name(catalog['channel'], 'Kênh')} [{catalog['channel_key']}]"
        suffix = f" {safe_name(video['title'], key, 95)} [{key}].mp4"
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

    def materialize(self, catalog, key):
        source = self.file(key)
        locations = self.places(catalog, key)
        for path in locations:
            if path.exists():
                if path.samefile(source) or (path.stat().st_size == source.stat().st_size
                                              and fingerprint(path) == self.records[key]['sha256']):
                    continue
                # Retain conflicting local data when rebuilding a managed view.
                self.preserve(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, path)
            except OSError:
                if shutil.disk_usage(path.parent).free < source.stat().st_size + RESERVE:
                    raise LowSpace()
                try:
                    with source.open('rb') as src, path.open('xb') as output:
                        shutil.copyfileobj(src, output, 8 * MIB)
                except OSError:
                    # Keep any partial copy for inspection on the next run.
                    raise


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

    def start(self, destination, catalog, ids, quality):
        previous = self.read()
        if previous:
            self.history.mkdir(exist_ok=True)
            atomic_write(self.history / f"{previous['id']}.json", json.dumps(previous, ensure_ascii=False).encode('utf-8'))
        job = dict(folder=str(destination), catalog=catalog, quality=quality,
                   queue=dict.fromkeys(ids, 'pending'), errors={}, finished={}, cancelled=False,
                   id=uuid4().hex, created_at=datetime.now(timezone.utc).isoformat())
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

    def run(self, job, process, tools, log, notify=lambda key, state, detail: None):
        if not Path(job['folder']).is_dir():
            raise ValueError('Không tìm thấy thư mục lưu. Kiểm tra ổ đĩa rồi bấm Tiếp tục.')
        job['pause_reason'] = 'interrupted'
        self.save(job)
        library = DownloadLibrary(job['folder'])
        catalog = job['catalog']
        legacy = library.legacy_files()
        for key, state in job['queue'].items():
            if process.cancelled.is_set():
                break
            if state != 'pending':
                continue
            try:
                notify(key, 'preparing', None)
                log(f"Đang xử lý: {catalog['videos'][key]['title']}")
                duration = catalog['videos'][key]['duration']
                existing = library.status(key, verify=True) == 'ready'
                if not existing and key not in library.records and library.file(key).is_file():
                    orphan = library.file(key)
                    if process.verify_mp4(tools, orphan, duration):
                        library.register(key, orphan)
                        existing = True
                if not existing and key in legacy and not library.file(key).exists():
                    existing = process.verify_mp4(tools, legacy[key], duration) and library.adopt(key, legacy[key])
                if process.cancelled.is_set():
                    break
                if not existing:
                    if shutil.disk_usage(library.root).free <= RESERVE:
                        raise LowSpace()
                    height = QUALITIES[job['quality']]
                    stage = library.inside(f'.youtube-library/work/{key}-{height or "best"}')
                    stage.mkdir(parents=True, exist_ok=True)
                    candidate, reason = process.download_one(tools, stage, key, height, log, RESERVE)
                    if process.cancelled.is_set():
                        break
                    if not candidate:
                        job['queue'][key] = 'unavailable' if reason.partition(':')[0] == 'unavailable' else 'failed'
                        job['errors'][key] = reason
                        self.record(job, key, notify)
                        continue
                    notify(key, 'verifying', None)
                    valid = process.verify_mp4(tools, candidate, duration)
                    if process.cancelled.is_set():
                        break
                    if not valid:
                        library.preserve(candidate)
                        raise ValueError('MP4 không qua kiểm tra hình, tiếng hoặc thời lượng.')
                    library.register(key, candidate)
                if process.cancelled.is_set():
                    break
                notify(key, 'saving', None)
                library.materialize(catalog, key)
                job['queue'][key] = 'existing' if existing else 'done'
                job['errors'].pop(key, None)
            except LowSpace:
                job['pause_reason'] = 'space'
                log('Tạm dừng vì không đủ chỗ trống. Dọn ổ đĩa rồi bấm Tiếp tục.')
                break
            except (ValueError, OSError) as err:
                if getattr(err, 'errno', None) == 28 or getattr(err, 'winerror', None) == 112:
                    job['pause_reason'] = 'space'
                    log('Tạm dừng vì ổ đĩa đầy. Dọn ổ đĩa rồi bấm Tiếp tục.')
                    break
                job['queue'][key] = 'failed'
                job['errors'][key] = str(err)
                log(f"✕ {key}: {err}")
            self.record(job, key, notify)
        if job['pause_reason'] != 'space':
            job['pause_reason'] = 'paused' if process.cancelled.is_set() and 'pending' in job['queue'].values() else ''
        self.save(job)
        return job
