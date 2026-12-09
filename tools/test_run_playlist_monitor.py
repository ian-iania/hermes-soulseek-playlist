import json
import tempfile
import unittest
from pathlib import Path

from run_playlist_monitor import ensure_download_authorized, progress_snapshot, should_continue


class PlaylistMonitorTests(unittest.TestCase):
    def test_snapshot_counts_verified_queued_and_pending_tracks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'progresso.json').write_text(json.dumps({'tracks': {
                '1': {'status': 'completed_verified', 'download_verified': True},
                '2': {'status': 'queued_pending'},
                '3': {'status': 'pending'},
            }}), encoding='utf-8')
            self.assertEqual(progress_snapshot(root), {
                'total': 3,
                'counts': {'completed_verified': 1, 'queued_pending': 1, 'pending': 1},
                'downloaded_verified': 1,
            })

    def test_monitor_refuses_to_start_when_download_gate_is_off(self):
        with self.assertRaises(PermissionError):
            ensure_download_authorized({'automatic_download_enabled': False,
                                        'user_authorized_downloads': True})

    def test_monitor_requires_explicit_user_authorization_too(self):
        with self.assertRaises(PermissionError):
            ensure_download_authorized({'automatic_download_enabled': True,
                                        'user_authorized_downloads': False})

    def test_monitor_accepts_both_explicit_download_gates(self):
        ensure_download_authorized({'automatic_download_enabled': True,
                                    'user_authorized_downloads': True})

    def test_continue_check_scopes_limited_pilot_to_selected_positions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'progresso.json'
            path.write_text(json.dumps({'tracks': {
                '1': {'position': 1, 'status': 'completed_verified', 'download_verified': True},
                '2': {'position': 2, 'status': 'pending'},
            }}), encoding='utf-8')
            self.assertFalse(should_continue(root, limit=1))
            self.assertTrue(should_continue(root))
            self.assertFalse(should_continue(root, positions=[1]))
            self.assertTrue(should_continue(root, positions=[2]))


if __name__ == '__main__':
    unittest.main()
