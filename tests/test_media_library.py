import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from media_library import DownloadJob, DownloadLibrary, LowSpace, build_catalog


CHANNEL = 'https://www.youtube.com/@example'
PLAYLIST = 'https://www.youtube.com/playlist?list=PLabcdefghijk'
FIRST, SECOND, THIRD = 'abcdefghijk', 'abcdefghij2', 'abcdefghij3'


def entry(key, title):
    return dict(id=key, title=title, duration=60)


def example_catalog():
    pages = {
        CHANNEL: dict(title='Channel', id='UCdemo', entries=[entry(FIRST, 'First'), entry(SECOND, 'Second')]),
        CHANNEL + '/playlists': dict(entries=[dict(id='PLabcdefghijk'), dict(id='PLabcdefghij2')]),
        PLAYLIST: dict(title='CON', entries=[None, entry(FIRST, 'First'), entry(THIRD, 'Third')]),
        PLAYLIST[:-1] + '2': dict(title='Other', entries=[entry(FIRST, 'First')]),
    }
    return build_catalog(CHANNEL, pages.get, lambda text: None, lambda: False)


class LibraryTests(unittest.TestCase):
    def test_preserves_playlist_order_and_reuses_one_mp4_in_multiple_places(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            catalog = example_catalog()
            self.assertEqual(catalog['playlists'][0]['entries'], [[FIRST, 2], [THIRD, 3]])
            self.assertEqual(len(catalog['unavailable']), 1)
            library = DownloadLibrary(root)
            file = root / 'verified.mp4'
            file.write_bytes(b'verified fixture')
            library.register(FIRST, file)
            library.materialize(catalog, FIRST)
            copies = library.places(catalog, FIRST)
            self.assertEqual(len(copies), 2)
            self.assertTrue(copies[0].name.startswith('00002 '))
            self.assertTrue(copies[0].parent.name.startswith('_CON'))
            self.assertTrue(all(path.samefile(library.file(FIRST)) for path in copies))
            self.assertEqual(library.places(catalog, SECOND)[0].parent.name, 'Ngoài playlist')
            library.file(FIRST).write_bytes(b'modified fixture')
            self.assertEqual(library.status(FIRST, verify=True), 'damaged')

    def test_job_resumes_after_low_space_without_redownloading_successes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job_store = DownloadJob(root / 'job.json')
            catalog = example_catalog()
            job = job_store.start(root, catalog, [FIRST, SECOND], 'Tối đa 720p')
            process = MagicMock(cancelled=threading.Event())
            attempts = []

            def download(tools, stage, key, height, log, reserve):
                attempts.append((key, height))
                if attempts == [(FIRST, 720), (SECOND, 720)]:
                    raise LowSpace()
                file = stage / f'{key}.mp4'
                file.write_bytes(b'download')
                return file, ''

            process.download_one.side_effect = download
            with patch('media_library.shutil.disk_usage', return_value=MagicMock(free=10**12)):
                job_store.run(job, process, {}, lambda text: None)
                reopened = DownloadJob(root / 'job.json')
                saved = reopened.read()
                self.assertEqual(saved['queue'], {FIRST: 'done', SECOND: 'pending'})
                self.assertEqual(saved['pause_reason'], 'space')
                reopened.run(saved, process, {}, lambda text: None)
                self.assertEqual(reopened.read()['queue'], {FIRST: 'done', SECOND: 'done'})
            new_job = job_store.start(root, catalog, [THIRD], 'Tối đa 480p')
            current, previous = DownloadJob(root / 'job.json').saved_runs(new_job)
            self.assertEqual(current['queue'], {THIRD: 'pending'})
            self.assertEqual(previous['queue'], {FIRST: 'done', SECOND: 'done'})
            self.assertEqual(set(previous['finished']), {FIRST, SECOND})
            self.assertEqual(attempts, [(FIRST, 720), (SECOND, 720), (SECOND, 720)])
