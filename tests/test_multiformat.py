import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from media_download import MediaProcess
from media_library import DownloadJob, DownloadLibrary, build_catalog, mp3_suffix
from media_subtitles import CaptionLimit, choose_tracks, download_caption, fetch_track, read_metadata, validate_srt
from tests.test_media_library import FIRST, SECOND, example_catalog


SRT = '1\n00:00:00,100 --> 00:00:01,500\nTiếng Việt\n'
TOOLS_FOLDER = Path(__file__).resolve().parents[1] / 'dist/windows/YouTubeAutoUploader/tools'


def track(lang, fmt='srt', *, asr=False, translation=None):
    query = f'lang={lang}&fmt={fmt}' + ('&kind=asr' if asr else '')
    if translation:
        query += f'&tlang={translation}'
    return {'url': 'https://www.youtube.com/api/timedtext?' + query, 'ext': fmt}


class CaptionTests(unittest.TestCase):
    def test_official_first_same_language_only_and_asr_must_be_original_track(self):
        info = {'subtitles': {'en': [track('en', 'vtt'), track('en')], 'live_chat': [track('en')]},
                'automatic_captions': {'en-orig': [track('en', asr=True)], 'vi': [track('en', asr=True, translation='vi')],
                                        'fr': [track('fr', asr=True)], 'de': [track('de')]}}
        selected, _ = choose_tracks(info, 'original', True)
        self.assertEqual([(item['language'], item['source'], item['ext']) for item in selected], [('en', 'official', 'srt')])
        self.assertEqual(selected[0]['alternatives'][0]['ext'], 'vtt')
        self.assertEqual(choose_tracks(info, 'official', True)[0][0]['source'], 'official')
        self.assertEqual(choose_tracks(info, 'fr', True)[0][0]['source'], 'asr')
        for lang, allow in [('fr', False), ('vi', True), ('de', True)]:
            self.assertEqual(choose_tracks(info, lang, allow), ([], 'no_subs'))
        self.assertEqual(choose_tracks({'subtitles': {'en': [track('en')]}}, 'original', True), ([], 'unknown_language'))

    def test_validate_srt_allows_overlap_and_rejects_bad_payloads(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'Bài học.srt'
            path.write_text(SRT + '\n2\n00:00:01,000 --> 00:00:02,500\nCue overlap', encoding='utf-8-sig')
            self.assertTrue(validate_srt(path))
            for content in ('', '<html>error</html>', 'WEBVTT\n' + SRT, '{"status": 429}',
                            SRT.replace('01,500', '00,100'), SRT.replace('00:00:00', '-00:00:00'),
                            SRT + '\n2\ninvalid cue\ntext'):
                path.write_text(content, encoding='utf-8')
                self.assertFalse(validate_srt(path))

    def test_429_honors_retry_after_and_does_not_try_another_representation(self):
        process = MediaProcess()
        process.cancelled = MagicMock()
        process.cancelled.wait.return_value = False
        chosen = choose_tracks({'subtitles': {'en': [track('en'), track('en', 'vtt')]}}, 'en', True)[0][0]
        opener = MagicMock()
        opener.open.side_effect = HTTPError(chosen['url'], 429, 'Limit', {'Retry-After': '1800'}, None)
        before = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp, patch('media_subtitles.build_opener', return_value=opener):
            with self.assertRaises(CaptionLimit) as error:
                download_caption(process, {}, chosen, Path(temp), FIRST, lambda line: None)
        self.assertGreaterEqual(error.exception.until, before + timedelta(minutes=30))
        self.assertEqual(opener.open.call_count, 1)

    def test_missing_metadata_is_distinct_from_no_captions(self):
        process = MediaProcess()

        def metadata(command, line):
            self.assertIn('--skip-download', command)
            self.assertNotIn('--write-subs', command)
            line('ERROR: HTTP Error 403: Forbidden')
            return 1

        with patch.object(process, 'run', side_effect=metadata), self.assertRaisesRegex(ValueError, '403'):
            read_metadata(process, {'yt-dlp': 'mock', 'deno': 'mock'}, FIRST, lambda text: None)


class FormatQueueTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='archive-fixture-')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'Tệp tiếng Việt'
        self.root.mkdir()
        self.catalog = example_catalog()
        self.store = DownloadJob(Path(folder.name) / 'job.json')
        self.process = MagicMock(cancelled=threading.Event())
        self.process.verify_mp4.return_value = True
        self.process.verify_mp3.return_value = True
        self.process.download_one.side_effect = self.fake_mp4
        self.process.make_mp3.side_effect = self.fake_mp3
        disk = patch('media_library.shutil.disk_usage', return_value=MagicMock(free=10**12))
        disk.start()
        self.addCleanup(disk.stop)

    def fake_mp4(self, tools, stage, key, height, log, reserve):
        path = stage / f'{key}.mp4'
        path.write_bytes(f'mp4-{height}'.encode())
        return path, ''

    def fake_mp3(self, tools, stage, key, bitrate, mp4, log, reserve):
        path = stage / f'{key}.mp3'
        path.write_bytes(f'mp3-{bitrate}'.encode())
        return path

    def fake_caption(self, process, tools, track, stage, key, log):
        path = stage / 'cap.srt'
        path.write_text(SRT, encoding='utf-8')
        return path

    def run_job(self, formats, ids=(FIRST,), **options):
        job = self.store.start(self.root, self.catalog, ids, options.pop('quality', 'Tối đa 720p'), formats, **options)
        return self.store.run(job, self.process, {}, lambda line: None)

    def test_single_video_catalog_does_not_scan_channel_playlists(self):
        url = f'https://www.youtube.com/watch?v={FIRST}'
        metadata = MagicMock(return_value={'id': FIRST, 'title': 'Bài mở đầu', 'channel': 'Kênh'})
        result = build_catalog(url, metadata, lambda line: None, lambda: False)
        self.assertEqual(tuple(result['videos']), (FIRST,))
        metadata.assert_called_once_with(url)

    def test_mp3_only_without_mp4_and_bitrate_variants(self):
        first = self.run_job(('mp3',))
        self.assertEqual(first['outputs'][FIRST]['mp3']['state'], 'done')
        self.process.download_one.assert_not_called()
        self.assertIsNone(self.process.make_mp3.call_args.args[4])
        high = self.run_job(('mp3',), bitrate=320)
        self.assertEqual(high['outputs'][FIRST]['mp3']['state'], 'done')
        library = DownloadLibrary(self.root)
        self.assertEqual(library.file(FIRST, '.mp3').read_bytes(), b'mp3-128')
        self.assertEqual(library.file(FIRST, mp3_suffix(320)).read_bytes(), b'mp3-320')
        again = self.run_job(('mp3',))
        self.assertEqual(again['outputs'][FIRST]['mp3']['state'], 'existing')
        self.assertEqual(self.process.make_mp3.call_count, 2)

    def test_all_formats_share_paths_and_keep_failed_product_separate(self):
        metadata = {'subtitles': {'vi': [track('vi')], 'en': [track('en')]}}
        with patch('media_library.read_metadata', return_value=metadata), patch('media_library.download_caption', side_effect=self.fake_caption):
            job = self.run_job(('mp4', 'mp3', 'srt'), subtitle='official')
            repeated = self.run_job(('mp4', 'mp3', 'srt'), subtitle='official')
        self.assertEqual({name: result['state'] for name, result in job['outputs'][FIRST].items()}, dict.fromkeys(('mp4', 'mp3', 'srt'), 'done'))
        self.assertEqual(repeated['queue'][FIRST], 'existing')
        library = DownloadLibrary(self.root)
        self.assertEqual(self.process.make_mp3.call_args.args[4], library.file(FIRST))
        self.process.download_one.assert_called_once()
        for suffix in ('.mp4', '.mp3', '.vi.srt', '.en.srt'):
            paths = library.places(self.catalog, FIRST, suffix)
            self.assertEqual(len(paths), 2)
            self.assertTrue(all(path.samefile(library.file(FIRST, suffix)) for path in paths))
        with patch('media_library.read_metadata', return_value={}) as read:
            absent = self.run_job(('srt',), subtitle='ja')
        self.assertEqual(absent['outputs'][FIRST]['srt']['state'], 'no_subs')
        read.assert_called_once()
        self.process.download_one.assert_called_once()

    def test_interrupted_conversion_resumes_mp3_without_downloading_mp4_again(self):
        def interrupted(*args):
            self.process.cancelled.set()
            raise ValueError('Dừng trong lúc chuyển đổi')

        self.process.make_mp3.side_effect = interrupted
        self.run_job(('mp4', 'mp3'))
        saved = self.store.read()
        self.assertEqual(saved['pause_reason'], 'paused')
        self.assertEqual(saved['outputs'][FIRST]['mp4']['state'], 'done')
        self.assertEqual(saved['outputs'][FIRST]['mp3']['state'], 'pending')
        self.process.cancelled.clear()
        self.process.make_mp3.side_effect = self.fake_mp3
        self.store.run(saved, self.process, {}, lambda text: None)
        self.assertEqual(self.store.read()['outputs'][FIRST]['mp3']['state'], 'done')
        self.process.download_one.assert_called_once()

    def test_retry_selected_keeps_existing_mp4_and_does_not_retry_other_format(self):
        self.process.make_mp3.side_effect = ValueError('Chuyển đổi thất bại')
        with patch('media_library.read_metadata', side_effect=ValueError('HTTP 403')) as metadata:
            job = self.run_job(('mp4', 'mp3', 'srt'))
            self.assertEqual(job['outputs'][FIRST]['mp4']['state'], 'done')
            self.assertEqual(job['outputs'][FIRST]['mp3']['state'], 'failed')
            self.assertEqual(job['outputs'][FIRST]['srt']['state'], 'unverified')
            self.store.retry(job, ('mp3',))
            self.process.make_mp3.side_effect = self.fake_mp3
            self.store.run(self.store.read(), self.process, {}, lambda text: None, selected=('mp3',))
        self.assertEqual(self.store.read()['outputs'][FIRST]['mp3']['state'], 'done')
        metadata.assert_called_once()
        self.process.download_one.assert_called_once()

    def test_caption_limit_is_persisted_while_other_products_continue(self):
        retry = datetime.now(timezone.utc) + timedelta(minutes=6)
        with patch('media_library.read_metadata', side_effect=CaptionLimit(retry)) as metadata:
            job = self.run_job(('mp3', 'srt'), ids=(FIRST, SECOND))
            self.assertEqual(job['pause_reason'], 'caption_limit')
            self.assertEqual(job['caption_retry_at'], retry.isoformat())
            self.store.run(self.store.read(), self.process, {}, lambda text: None)
        metadata.assert_called_once()
        self.assertTrue(all(outputs['mp3']['state'] == 'done' and outputs['srt']['state'] == 'pending'
                            for outputs in self.store.read()['outputs'].values()))

    def test_v0112_job_and_index_still_reuse_existing_mp4(self):
        library = DownloadLibrary(self.root)
        local = self.root / 'clip.mp4'
        local.write_bytes(b'old mp4')
        library.register(FIRST, local)
        existing_view = library.file(FIRST)
        old = {'id': 'legacy-fixture', 'created_at': '2026-01-01T00:00:00+00:00', 'folder': str(self.root),
               'catalog': self.catalog, 'quality': 'Tối đa 1080p', 'queue': {FIRST: 'pending'}, 'errors': {}, 'cancelled': False}
        self.store.path.write_text(json.dumps(old), encoding='utf-8')
        resumed = self.store.run(self.store.read(), self.process, {}, lambda text: None)
        self.assertEqual(resumed['outputs'][FIRST]['mp4']['state'], 'existing')
        with patch('media_library.read_metadata', return_value={'subtitles': {'vi': [track('vi')]}}), \
                patch('media_library.download_caption', side_effect=self.fake_caption):
            self.assertEqual(self.run_job(('srt',), subtitle='vi')['outputs'][FIRST]['srt']['state'], 'done')
        self.assertEqual(existing_view.read_bytes(), b'old mp4')
        self.assertEqual(len(self.store.saved_runs(self.store.read())), 2)
        self.process.download_one.assert_not_called()
        self.process.make_mp3.assert_not_called()

    def test_known_video_quality_variant_does_not_replace_previous_file(self):
        self.run_job(('mp4',))
        self.run_job(('mp4',), quality='Tối đa 480p')
        library = DownloadLibrary(self.root)
        self.assertEqual(library.file(FIRST).read_bytes(), b'mp4-720')
        self.assertEqual(library.file(FIRST, '.480.mp4').read_bytes(), b'mp4-480')


@unittest.skipUnless((TOOLS_FOLDER / 'ffmpeg.exe').is_file(), 'Windows package tools are not built')
class PackagedCodecTests(unittest.TestCase):
    def test_ffmpeg_mp3_and_vtt_to_srt_on_vietnamese_paths(self):
        tools = {tool: str(TOOLS_FOLDER / (tool + '.exe')) for tool in ('ffmpeg', 'ffprobe', 'yt-dlp', 'deno')}
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'Bài thử nghiệm'
            folder.mkdir()
            source = folder / 'Gốc.mp4'
            subprocess.run([tools['ffmpeg'], '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=160x90:d=2',
                            '-f', 'lavfi', '-i', 'sine=duration=2', '-c:v', 'libx264', '-c:a', 'aac', str(source)], check=True)
            before = source.read_bytes()
            process = MediaProcess()
            output = process.make_mp3(tools, folder, FIRST, 128, source, lambda text: None, 0)
            self.assertTrue(process.verify_mp3(tools, output, 2))
            self.assertFalse(process.verify_mp3(tools, source, 2))
            output.write_bytes(b'')
            self.assertFalse(process.verify_mp3(tools, output, 2))
            self.assertEqual(source.read_bytes(), before)
            response = MagicMock()
            response.__enter__.return_value.read.side_effect = [b'WEBVTT\n\n00:00:00.100 --> 00:00:01.500\nCaption\n', b'']
            opener = MagicMock()
            opener.open.return_value = response
            with patch('media_subtitles.build_opener', return_value=opener):
                selected = choose_tracks({'subtitles': {'en': [track('en', 'vtt')]}}, 'en', True)[0][0]
                path = fetch_track(process, tools, selected, folder, FIRST, lambda text: None)
            self.assertTrue(validate_srt(path))
