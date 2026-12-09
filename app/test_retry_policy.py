import json
import tempfile
import unittest
from pathlib import Path

import retry_policy as rp
import runner

NOW = 1_800_000_000.0


def record(position=1, status='notfound', **extra):
    value = {'position': position, 'spotify_id': f'id{position}', 'status': status}
    value.update(extra)
    return value


class ScheduleTests(unittest.TestCase):
    def test_backoff_grows_then_repeats_every_six_hours(self):
        self.assertEqual([rp.delay(n) for n in range(7)], [1800, 3600, 7200, 14400, 21600, 21600, 21600])

    def test_first_failure_is_scheduled_not_retried_immediately(self):
        item = record()
        self.assertTrue(rp.schedule(item, NOW))
        self.assertEqual(item['first_failed_at'], NOW)
        self.assertEqual(item['next_retry_at'], NOW + 1800)
        self.assertEqual(rp.due({'1': item}, NOW), [])
        self.assertEqual(rp.due({'1': item}, NOW + 1800), [('1', 'automatica')])

    def test_gives_up_after_seven_days_but_manual_still_works(self):
        item = record(first_failed_at=NOW - rp.WINDOW_SECONDS, retry_count=9)
        rp.schedule(item, NOW)
        self.assertTrue(item['retry_exhausted'])
        self.assertEqual(rp.due({'1': item}, NOW + 10 ** 6), [])
        self.assertEqual(rp.due({'1': item}, NOW, forced='todas'), [('1', 'manual')])

    def test_success_clears_pending_schedule(self):
        item = record(status='completed_verified', next_retry_at=NOW, retry_exhausted=True)
        rp.schedule(item, NOW)
        self.assertNotIn('next_retry_at', item)
        self.assertNotIn('retry_exhausted', item)

    def test_only_zero_byte_remote_queue_older_than_six_hours_is_stalled(self):
        base = dict(status='queued_pending', transfer_id='t', candidate={'username': 'u'},
                    last_progress_at=NOW - rp.STALLED_QUEUE_SECONDS)
        self.assertTrue(rp.stalled_remote_queue(record(**base), NOW))
        self.assertFalse(rp.stalled_remote_queue(record(**dict(base, bytes_transferred=10)), NOW))
        self.assertFalse(rp.stalled_remote_queue(record(**dict(base, last_progress_at=NOW - 60)), NOW))

    def test_manual_request_never_touches_a_transfer_with_bytes(self):
        records = {'1': record(status='downloading', transfer_id='t', bytes_transferred=5),
                   '2': record(2, status='completed_verified'), '3': record(3, status='pending')}
        self.assertEqual(rp.due(records, NOW, forced='todas'), [])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'Playlist'
        (self.root / 'buscas').mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, records):
        (self.root / 'progresso.json').write_text(json.dumps({'tracks': records}))

    def read(self):
        return json.loads((self.root / 'progresso.json').read_text())['tracks']

    def test_due_track_is_reset_and_old_search_cache_archived(self):
        (self.root / 'buscas/001-attempt1-state.json').write_text('{}')
        (self.root / 'buscas/002-attempt1-state.json').write_text('{}')
        self.write({'1': record(first_failed_at=NOW - 4000, next_retry_at=NOW - 1, attempts=[{}],
                                candidates=[{'x': 1}], errors=[{'phase': 'notfound'}])})
        result = rp.apply(self.root, now=NOW)
        self.assertEqual(result['reset'], [{'position': 1, 'reason': 'automatica'}])
        item = self.read()['1']
        self.assertEqual(item['status'], 'pending')
        self.assertEqual(item['retry_count'], 1)
        for key in ('candidates', 'attempts', 'errors', 'next_retry_at'):
            self.assertNotIn(key, item)
        self.assertEqual(item['retry_history'][0]['status'], 'notfound')
        self.assertFalse((self.root / 'buscas/001-attempt1-state.json').exists())
        self.assertTrue((self.root / 'buscas/002-attempt1-state.json').exists())
        self.assertEqual(len(list((self.root / 'buscas/historico').glob('001-*/001-attempt1-state.json'))), 1)

    def test_rejected_download_is_moved_aside_so_a_new_copy_can_arrive(self):
        received = self.root.parent / 'Downloads' / 'Playlist' / '001'
        received.mkdir(parents=True)
        (received / 'bad.wav').write_text('x')
        self.write({'1': record(status='validation_failed', next_retry_at=NOW - 1, first_failed_at=NOW - 2000)})
        rp.apply(self.root, now=NOW)
        self.assertFalse((received / 'bad.wav').exists())
        self.assertEqual(len(list(received.glob('rejeitados/*/bad.wav'))), 1)

    def test_manual_request_file_is_consumed_and_reopens_window(self):
        self.write({'1': record(retry_exhausted=True, first_failed_at=NOW - 10 ** 7),
                    '2': record(2, next_retry_at=NOW + 999, first_failed_at=NOW)})
        rp.request(self.root, [1])
        result = rp.apply(self.root, now=NOW)
        self.assertEqual(result['reset'], [{'position': 1, 'reason': 'manual'}])
        self.assertFalse((self.root / rp.REQUEST_FILE).exists())
        tracks = self.read()
        self.assertNotIn('retry_exhausted', tracks['1'])
        self.assertNotIn('first_failed_at', tracks['1'])
        self.assertEqual(tracks['2']['status'], 'notfound')

    def test_stalled_queue_is_cancelled_in_slskd_before_reset(self):
        calls = []
        class Api:
            def cancel(self, username, transfer_id):
                calls.append((username, transfer_id))
        self.write({'1': record(status='queued_pending', transfer_id='t1', candidate={'username': 'u1'},
                                last_progress_at=NOW - rp.STALLED_QUEUE_SECONDS - 1)})
        result = rp.apply(self.root, now=NOW, api=Api())
        self.assertEqual(calls, [('u1', 't1')])
        self.assertEqual(result['reset'][0]['reason'], 'fila_remota_parada')
        self.assertEqual(self.read()['1']['status'], 'pending')

    def test_failed_cancel_leaves_the_queue_alone(self):
        class Api:
            def cancel(self, username, transfer_id):
                raise runner.ApiError(500)
        self.write({'1': record(status='queued', transfer_id='t1', candidate={'username': 'u1'},
                                last_progress_at=NOW - rp.STALLED_QUEUE_SECONDS - 1)})
        result = rp.apply(self.root, now=NOW, api=Api())
        self.assertEqual(result['skipped'], [{'position': 1, 'why': 'cancelamento_falhou'}])
        self.assertEqual(self.read()['1']['status'], 'queued')

    def test_waits_for_an_active_runner(self):
        self.write({'1': record(next_retry_at=NOW - 1, first_failed_at=NOW - 2000)})
        with runner.single_instance(self.root):
            with self.assertRaises(RuntimeError):
                rp.apply(self.root, now=NOW)
        self.assertEqual(self.read()['1']['status'], 'notfound')

    def test_reset_track_is_searched_again_by_the_runner(self):
        self.write({'1': record(next_retry_at=NOW - 1, first_failed_at=NOW - 2000)})
        rp.apply(self.root, now=NOW)
        track = {'position': 1, 'spotify_id': 'id1', 'title': 'T', 'artists_display': 'A',
                 'duration_ms': 1000, 'version_requires_review': False}
        searched = []
        batch = runner.Runner(self.root, [track], {'automatic_download_enabled': True},
                              api=object(), matcher=lambda *a: [], max_wait=0)
        batch.find_candidates = lambda t: searched.append(t['position']) or []
        result = batch.run(download=True)
        self.assertEqual(searched, [1])
        self.assertEqual(result['tracks']['1']['status'], 'notfound')
        self.assertEqual(result['tracks']['1']['retry_count'], 1)


if __name__ == '__main__':
    unittest.main()
