import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_download import MediaProcess, download_tool_paths, source_url, update_bundled_ytdlp


TOOLS = {'yt-dlp': 'yt-dlp.exe', 'ffmpeg': 'ffmpeg.exe', 'deno': 'deno.exe'}


class MediaTests(unittest.TestCase):
    def test_portable_bundle_works_without_system_tools(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundled = root / 'app' / 'tools'
            bundled.mkdir(parents=True)
            local = root / 'data'
            local.mkdir()
            ending = '.exe' if os.name == 'nt' else ''
            for name in ('yt-dlp', 'ffmpeg', 'ffprobe', 'deno'):
                (bundled / (name + ending)).touch()
            with patch('media_download.tool_path', side_effect=AssertionError('System tool lookup')):
                tools = download_tool_paths(local, bundled.parent)
            self.assertEqual({Path(path).parent for path in tools.values()}, {bundled})

    def test_failed_update_preserves_previous_engine_then_uses_valid_update(self):
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp)
            directory = local / 'download-tools'
            directory.mkdir()
            engine = directory / 'yt-dlp.exe'
            engine.write_bytes(b'previous')
            process = MediaProcess()
            process.run = MagicMock(return_value=1)
            self.assertFalse(update_bundled_ytdlp(process, local, engine, lambda text: None))
            self.assertEqual(engine.read_bytes(), b'previous')

            def run(command, log):
                if '--update' in command:
                    Path(command[0]).write_bytes(b'new release')
                else:
                    log('2026.12.06')
                return 0

            process.run.side_effect = run
            self.assertTrue(update_bundled_ytdlp(process, local, engine, lambda text: None))
            self.assertEqual(engine.read_bytes(), b'new release')

    def test_accepts_public_channel_tabs_and_playlist_preserving_scope(self):
        self.assertEqual(source_url('https://www.youtube.com/@Kênh/featured?si=x'),
                         'https://www.youtube.com/@K%C3%AAnh')
        self.assertEqual(source_url('https://www.youtube.com/@channel/shorts'),
                         'https://www.youtube.com/@channel/shorts')
        self.assertEqual(source_url('https://m.youtube.com/watch?v=abcdefghijk&list=PL0123456789'),
                         'https://www.youtube.com/playlist?list=PL0123456789')
        for url in ('https://youtu.be/abcdefghijk', 'https://www.youtube.com/watch?v=abcdefghijk',
                    'https://www.youtube.com/shorts/abcdefghijk'):
            self.assertEqual(source_url(url), 'https://www.youtube.com/watch?v=abcdefghijk')
        for url in ('https://www.youtube.com@other.example/@channel', 'https://other.example/playlist?list=PL0123456789',
                    'https://www.youtube.com/@channel/playlists', 'https://www.youtube.com/watch?v=invalid'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                source_url(url)

    def test_scan_returns_unique_ids_and_skips_unavailable_and_live(self):
        process = MediaProcess()
        entries = [
            dict(id='abcdefghijk', title='Bài giảng'), dict(id='abcdefghijk', title='Duplicate'),
            dict(id='0123456789A', title='Restricted', availability='private'),
            dict(id='0123456789B', title='Live', live_status='is_live'),
            dict(id='0123456789C', title='Replay', live_status='was_live'),
        ]

        def run(command, on_line):
            self.assertIn('--flat-playlist', command)
            for item in entries:
                on_line(json.dumps(item))
            return 0

        with patch.object(process, 'run', side_effect=run):
            self.assertEqual(process.scan(TOOLS, 'https://www.youtube.com/@channel', lambda line: None),
                             (0, {'abcdefghijk': 'Bài giảng', '0123456789C': 'Replay'}, 2))

    def test_download_uses_scanned_ids_and_counts_only_confirmed_mp4(self):
        process = MediaProcess()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / '.youtube-download-archive.txt').write_text('youtube 0123456789A\n', encoding='utf-8')
            path = folder / 'Bài giảng [abcdefghijk].mp4'
            path.write_bytes(b'fixture')

            def run(command, on_line):
                batch = Path(command[-1])
                self.assertEqual(batch.read_text(encoding='utf-8').splitlines(), [
                    'https://www.youtube.com/watch?v=abcdefghijk',
                    'https://www.youtube.com/watch?v=0123456789A',
                    'https://www.youtube.com/watch?v=0123456789B'])
                self.assertIn('--no-overwrites', command)
                self.assertIn('--continue', command)
                on_line('MP4DONE:abcdefghijk:' + json.dumps(str(path)))
                on_line('ERROR: 0123456789B: Video unavailable')
                return 1

            entries = {'abcdefghijk': 'Bài giảng', '0123456789A': 'Previous', '0123456789B': 'Unavailable'}
            with patch.object(process, 'run', side_effect=run):
                self.assertEqual(process.download(TOOLS, folder, entries, lambda line: None), (1, 1, 1, 1))

    def test_download_one_delivers_progress_and_keeps_unavailable_reason(self):
        key = 'abcdefghijk'
        progress = {'status': 'downloading', 'downloaded_bytes': 128, 'total_bytes': 256}
        process = MediaProcess()
        events, logs = [], []
        process.on_progress = lambda *event: events.append(event)

        def run(command, on_line, stop_when):
            on_line('MP4PROGRESS:' + json.dumps(progress))
            on_line('MP4PROCESS:Merger')
            on_line('ERROR: Video unavailable: removed by owner')
            return 1

        with tempfile.TemporaryDirectory() as temp, patch.object(process, 'run', side_effect=run):
            result = process.download_one(TOOLS, Path(temp), key, 720, logs.append, 0)
        self.assertEqual(events, [(key, 'downloading', progress), (key, 'processing', None)])
        self.assertEqual(result, (None, 'unavailable: ERROR: Video unavailable: removed by owner'))
        self.assertFalse(any(line.startswith('MP4') for line in logs))

    def test_mp3_audio_only_uses_independent_command_and_staging(self):
        process = MediaProcess()
        process._lame_available = True
        key = 'abcdefghijk'

        def run(command, on_line, stop_when):
            self.assertEqual(command[command.index('-f') + 1], 'bestaudio/best')
            self.assertEqual(command[command.index('--audio-quality') + 1], '192K')
            self.assertNotIn('--download-archive', command)
            self.assertNotIn('--recode-video', command)
            self.assertLess(command.index('--progress-template'), command.index('--'))
            (Path(command[command.index('-P') + 1]) / (key + '.mp3')).write_bytes(b'fixture')
            return 0

        with tempfile.TemporaryDirectory() as temp, patch.object(process, 'run', side_effect=run):
            result = process.make_mp3(TOOLS, Path(temp), key, 192, None, lambda line: None, 0)
            self.assertEqual(result.name, key + '.mp3')
