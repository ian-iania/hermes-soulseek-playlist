"""Offline acceptance tests for the fresh-search command, not real tracks."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name('refazer_buscas.py')

class FreshSearchTests(unittest.TestCase):
    def test_terminal_success_with_transferred_bytes_is_not_active(self):
        from refazer_buscas import classify_live_batch
        batch = {'transfers': [{'filename': 'Fascination Street.mp3',
                                'state': 'Completed, Succeeded', 'bytesTransferred': 12799778}]}
        result = classify_live_batch(batch, {'candidate': {'filename': 'Fascination Street.mp3'}})
        self.assertEqual(result['classification'], 'terminal_success')

    def test_terminal_failure_with_transferred_bytes_is_not_active(self):
        from refazer_buscas import classify_live_batch
        batch = {'transfers': [{'filename': 'Fascination Street.mp3',
                                'state': 'Completed, Rejected', 'bytesTransferred': 25}]}
        result = classify_live_batch(batch, {'candidate': {'filename': 'Fascination Street.mp3'}})
        self.assertEqual(result['classification'], 'terminal_failure')

    def test_position_filter_limits_a_batch_without_touching_other_tracks(self):
        from refazer_buscas import RESEARCHABLE_STATUSES, select_tracks
        tracks = [{'position': n, 'version_requires_review': False} for n in range(1, 6)]
        progress = {str(n): {'status': 'notfound'} for n in range(1, 6)}
        selected = select_tracks(tracks, progress, RESEARCHABLE_STATUSES, {2, 4})
        self.assertEqual([track['position'] for track in selected], [2, 4])

    def test_offline_default_selects_retryable_unresolved_statuses_and_never_writes(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
            root = Path(folder)
            tracks = [{'position': n, 'title': 'Fixture ' + str(n), 'artists_display': 'Test Artist',
                       'spotify_id': 'test' + str(n), 'duration_ms': 60000,
                       'version_requires_review': n == 2} for n in range(1, 12)]
            (root/'playlist.json').write_text(json.dumps({'tracks': tracks}))
            statuses = {1: 'notfound', 2: 'needs_review', 3: 'transfer_failed', 4: 'validation_failed',
                        5: 'queued_pending', 6: 'queued', 7: 'pending', 8: 'downloading',
                        9: 'completed_verified', 10: 'skipped_by_user', 11: 'search_error'}
            (root/'progresso.json').write_text(json.dumps({'tracks': {
                str(n): {'position': n, 'status': status} for n, status in statuses.items()}}))
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['positions'], [1, 3, 4, 5, 6, 7, 8, 11])
            narrow = subprocess.run([sys.executable, str(SCRIPT), '--root', str(root), '--notfound-only'],
                                    capture_output=True, text=True)
            self.assertEqual(narrow.returncode, 0, narrow.stderr)
            self.assertEqual(json.loads(narrow.stdout)['positions'], [1])
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})

    def test_search_uses_new_directory_and_does_not_reuse_cache_or_change_queues(self):
        from runner import ApiClient
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
            root = Path(folder)
            track = {'position': 1, 'title': 'Fixture', 'artists_display': 'Test Artist', 'spotify_id': 'test1', 'duration_ms': 60000}
            (root/'playlist.json').write_text(json.dumps({'tracks': [track]}))
            original = json.dumps({'downloaded_verified': 0, 'tracks': {'1': {'status': 'notfound'}}})
            (root/'progresso.json').write_text(original)
            (root/'criterios_busca.json').write_text('{}')
            (root/'buscas').mkdir()
            (root/'buscas/001-state.json').write_text(json.dumps({'id': 'stale', 'isComplete': True}))
            (root/'buscas/001-responses.json').write_text('[]')
            calls = []
            def transport(method, path, payload):
                calls.append((method, path, payload))
                if path == 'application': return {'server': {'isLoggedIn': True}}
                if method == 'POST' and path == 'searches':
                    return {'id': payload['id'], 'isComplete': True, 'searchText': payload['searchText']}
                if path.endswith('/responses'): return []
                raise AssertionError('Unexpected API action: ' + method + ' ' + path)
            with patch('runner.make_local_api', return_value=ApiClient(transport)), patch.object(sys, 'argv', [str(SCRIPT), '--search', '--root', str(root)]), contextlib.redirect_stdout(io.StringIO()):
                runpy.run_path(str(SCRIPT), run_name='__main__')
            self.assertTrue((root/'ultima_rebusca.json').exists(), 'fresh search must create a new report')
            latest = json.loads((root/'ultima_rebusca.json').read_text())
            report = json.loads(Path(latest['report']).read_text())
            self.assertEqual(report['counts'], {'searched': 1})
            self.assertGreaterEqual(sum(m == 'POST' and p == 'searches' for m,p,b in calls), 2)
            self.assertEqual((root/'progresso.json').read_text(), original)
            self.assertFalse(any('transfers' in p for m,p,b in calls))
            self.assertGreaterEqual(len(list(Path(latest['run_directory']).rglob('*-request.json'))), 2)

    def test_search_audits_queued_batch_and_skips_active_transfer_without_mutation(self):
        from runner import ApiClient
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
            root = Path(folder)
            tracks = [{'position': n, 'title': 'Fixture ' + str(n), 'artists_display': 'Test Artist',
                       'spotify_id': 'test' + str(n), 'duration_ms': 60000} for n in (1, 2)]
            (root/'playlist.json').write_text(json.dumps({'tracks': tracks}))
            original = {'tracks': {
                '1': {'position': 1, 'status': 'queued_pending', 'spotify_id': 'test1', 'batch_id': 'queued',
                      'candidate': {'username': 'p', 'filename': r'Music\\Fixture 1.wav', 'size': 100}},
                '2': {'position': 2, 'status': 'downloading', 'spotify_id': 'test2', 'batch_id': 'active',
                      'candidate': {'username': 'q', 'filename': r'Music\\Fixture 2.wav', 'size': 100}}}}
            raw_progress = json.dumps(original)
            (root/'progresso.json').write_text(raw_progress)
            (root/'criterios_busca.json').write_text(json.dumps({
                'search_query_strategy': 'broad_core_title', 'format_preference': ['MP3_CBR_320', 'WAV', 'AIFF']}))
            calls = []
            def transport(method, path, payload):
                calls.append((method, path, payload))
                if path == 'application': return {'server': {'isLoggedIn': True}}
                if path == 'transfers/downloads/batches/queued':
                    return {'id': 'queued', 'transfers': [{'filename': r'Music\\Fixture 1.wav',
                            'state': 'Queued, Remotely', 'bytesTransferred': 0, 'size': 100}]}
                if path == 'transfers/downloads/batches/active':
                    return {'id': 'active', 'transfers': [{'filename': r'Music\\Fixture 2.wav',
                            'state': 'InProgress', 'bytesTransferred': 25, 'size': 100}]}
                if method == 'POST' and path == 'searches':
                    return {'id': payload['id'], 'isComplete': True, 'searchText': payload['searchText']}
                if path.endswith('/responses'): return []
                raise AssertionError('Unexpected API action: ' + method + ' ' + path)
            with patch('runner.make_local_api', return_value=ApiClient(transport)), \
                 patch.object(sys, 'argv', [str(SCRIPT), '--search', '--root', str(root)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                runpy.run_path(str(SCRIPT), run_name='__main__')
            latest = json.loads((root/'ultima_rebusca.json').read_text())
            report = json.loads(Path(latest['report']).read_text())
            self.assertEqual(report['tracks']['1']['source_status'], 'queued_pending')
            self.assertEqual(report['tracks']['1']['live_batch']['classification'], 'queued_zero_bytes')
            self.assertEqual(report['tracks']['1']['status'], 'searched')
            self.assertEqual(report['tracks']['2']['live_batch']['classification'], 'active_transfer')
            self.assertEqual(report['tracks']['2']['status'], 'skipped_active_transfer')
            self.assertEqual((root/'progresso.json').read_text(), raw_progress)
            self.assertFalse(any(m == 'POST' and 'transfers' in p for m,p,_ in calls))
            self.assertEqual(sum(m == 'POST' and p == 'searches' for m,p,_ in calls), 2)

if __name__ == '__main__':
    unittest.main()
