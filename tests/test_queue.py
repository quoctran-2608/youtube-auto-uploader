import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from storage import History
from upload_queue import UploadQueue, pacific_midnight_after, estimate_remaining
from youtube_client import ExistingUpload, QuotaWait

UTC = timezone.utc


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.history = History(Path(self.temp.name))
        self.queue = UploadQueue(self.history)
        self.client = MagicMock(channel={'id': 'channel'}, channel_confirmed=True, playlist_id='list')
        self.rows = [{'path': 'a.mp4', 'title': 'A'}, {'path': 'b.mp4', 'title': 'B'}]
        self.queue.add(self.rows, 'channel', 'list', 'unlisted', False)

    def test_persists_sequence_and_does_not_duplicate_pending_items(self):
        self.assertEqual(self.queue.add(self.rows, 'channel', 'list', 'unlisted', False), 0)
        self.client.upload_or_resume.return_value = {'id': 1, 'state': 'Uploaded', 'verified': 'yes', 'error': ''}
        self.queue.process(self.queue.next(), self.client, lambda *args: None)
        restored = UploadQueue(self.history)
        self.assertEqual(json.loads(restored.next()['row_json'])['title'], 'B')
        self.assertEqual(restored.all()[0]['state'], 'done')

    def test_retry_group_only_requeues_network_failures_without_upload_records(self):
        self.queue.add([{'path': 'c.mp4', 'title': 'C'}], 'channel', 'list', 'private', True)
        first, second, third = self.queue.all()
        for item in (first, second, third):
            self.queue.update(item['id'], state='attention', error='ConnectionResetError: thao tác thất bại')
        self.history.claim('channel', 'some-digest', self.rows[0], 'list', 'unlisted', False)
        self.queue.update(second['id'], error='Upload dừng, kết quả chưa chắc chắn. ConnectionResetError')
        ids = {first['id'], second['id'], third['id']}
        self.assertEqual(self.queue.retry_failed_items(ids, 'channel', 'other-playlist'), 0)
        self.assertEqual(self.queue.retry_failed_items(ids, 'channel', 'list'), 1)
        self.assertEqual([item['state'] for item in self.queue.all()], ['attention', 'attention', 'pending'])
        self.assertEqual((self.queue.next()['privacy'], self.queue.next()['kids']), ('private', 1))
        self.assertEqual(self.queue.retry_failed_items(ids, 'channel', 'list'), 0)

    def test_quota_waits_until_pacific_midnight_and_survives_restart(self):
        now = datetime(2026, 7, 1, 12, tzinfo=UTC)
        self.client.upload_or_resume.side_effect = QuotaWait('quotaExceeded')
        self.queue.process(self.queue.next(now), self.client, lambda *args: None, now)
        restored = UploadQueue(self.history)
        self.assertIsNone(restored.next(now))
        self.assertEqual(restored.all()[0]['retry_at'], '2026-07-02T07:05:00+00:00')
        self.assertIsNotNone(restored.next(datetime(2026, 7, 2, 7, 6, tzinfo=UTC)))

    def test_channel_limit_waits_24_hours(self):
        now = datetime(2026, 11, 9, 12, tzinfo=UTC)
        self.client.upload_or_resume.side_effect = QuotaWait('uploadLimitExceeded')
        self.queue.process(self.queue.next(now), self.client, lambda *args: None, now)
        self.assertEqual(self.queue.all()[0]['retry_at'], '2026-11-10T12:00:00+00:00')

    def test_interrupted_is_never_automatically_uploaded_again(self):
        self.queue.update(self.queue.next()['id'], state='running')
        restored = UploadQueue(self.history)
        self.assertEqual(restored.all()[0]['state'], 'interrupted')
        self.assertEqual(json.loads(restored.next()['row_json'])['title'], 'B')

    def test_wrong_channel_never_uploads(self):
        self.client.channel = {'id': 'other'}
        with self.assertRaises(ValueError):
            self.queue.process(self.queue.next(), self.client, lambda *args: None)
        self.client.upload_or_resume.assert_not_called()

    def test_duplicate_persists_linked_video_and_is_not_retried(self):
        from diagnostics import duplicate_video_id, upload_issue, video_url

        key = self.history.claim('channel', 'digest', {'path': 'renamed-original.mp4', 'title': 'Original'},
                                 'old-list', 'unlisted', False)
        self.history.update(key, video_id='abcdefghijk', state='Uploaded', verified='yes')
        self.client.upload_or_resume.side_effect = ExistingUpload(self.history.get(key), 'Playlist khác.')
        self.queue.process(self.queue.next(), self.client, MagicMock())
        item = self.queue.all()[0]
        self.assertEqual(item['history_id'], key)
        self.assertEqual(upload_issue(item['error'])[0], 'Video trùng')
        self.assertEqual(video_url(duplicate_video_id(item['error'])), 'https://www.youtube.com/watch?v=abcdefghijk')
        self.assertEqual(self.queue.retry_failed_items({item['id']}, 'channel', 'list'), 0)

    def test_preflight_rate_limit_waits_but_unknown_upload_stays_red(self):
        from types import SimpleNamespace
        from googleapiclient.errors import HttpError

        now = datetime(2026, 12, 11, 3, tzinfo=UTC)
        error = HttpError(SimpleNamespace(status=429, reason='Too Many Requests'), b'{}')
        first = self.queue.next(now)
        self.client.upload_or_resume.side_effect = error
        self.queue.process(first, self.client, MagicMock(), now)
        self.assertIsNone(self.queue.next(now))
        self.assertEqual(self.queue.all()[0]['retry_at'], '2026-12-11T03:15:00+00:00')
        self.client.upload_or_resume.side_effect = RuntimeError('Upload dừng, kết quả chưa chắc chắn. YouTube API HTTP 429.')
        self.queue.process(first, self.client, MagicMock(), now)
        self.assertEqual(self.queue.all()[0]['state'], 'attention')

    def test_pacific_midnight_dst_transitions(self):
        cases = [((2026, 3, 8, 9), (2026, 3, 9, 7)), ((2026, 11, 1, 8), (2026, 11, 2, 8)),
                 ((2026, 3, 7, 12), (2026, 3, 8, 8)), ((2026, 10, 31, 12), (2026, 11, 1, 7))]
        for source, target in cases:
            expected = datetime(*target, 5, tzinfo=UTC)
            self.assertEqual(pacific_midnight_after(datetime(*source, tzinfo=UTC)), expected)

    def test_remaining_time_uses_queue_bytes_and_current_progress(self):
        items = [dict(id=1, state='running', row_json=json.dumps({'size_mb': 100})),
                 dict(id=2, state='pending', row_json=json.dumps({'size_mb': 50})),
                 dict(id=3, state='done', row_json=json.dumps({'size_mb': 900}))]
        self.assertEqual(estimate_remaining(items, 1, .5, 1024 * 1024), 100)
        self.assertIsNone(estimate_remaining(items, 1, .5, None))
        items[1]['row_json'] = json.dumps({'size_mb': 0})
        self.assertIsNone(estimate_remaining(items, 1, .5, 1024 * 1024))
