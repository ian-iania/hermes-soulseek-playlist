"""Offline identity tests for spreadsheet metadata, not audio verification."""
import importlib
import unittest

class ExternalLibraryTests(unittest.TestCase):
    def test_radio_edit_matches_only_same_version_and_duration(self):
        track = {'title': "It's Summertime - Lindstrom & Prins Thomas Radio Edit", 'artists_display': 'Morcheeba', 'duration_ms': 238752}
        row = {'artista_proposto': 'Morcheeba', 'tag_titulo_proposta': 'It’s Summertime (Lindstrom & Prins Thomas Radio Edit)', 'duracao_s': 238.8}
        self.assertIsNotNone(importlib.util.find_spec('external_library'), 'library matcher must exist')
        match = importlib.import_module('external_library').match_library_row
        self.assertTrue(match(track, row))

    def test_same_title_from_different_or_missing_artist_is_not_duplicate(self):
        from external_library import match_library_row
        track = {'title': 'Beautiful Burnout', 'artists_display': 'Underworld', 'duration_ms': 489266}
        for artist in ['Another Artist', None]:
            self.assertFalse(match_library_row(track, {'artista_proposto': artist, 'tag_titulo_proposta': 'Beautiful Burnout', 'duracao_s': 489.3}))

    def test_duration_must_be_present_and_within_six_seconds(self):
        from external_library import match_library_row
        track = {'title': 'Beautiful Burnout', 'artists_display': 'Underworld', 'duration_ms': 489266}
        for duration in [None, 900, float('nan'), 'not-a-duration']:
            self.assertFalse(match_library_row(track, {'artista_proposto': 'Underworld', 'tag_titulo_proposta': 'Beautiful Burnout', 'duracao_s': duration}))

    def test_runner_skips_external_library_entries_including_old_batches(self):
        import json
        from pathlib import Path
        import tempfile
        from unittest.mock import Mock
        from runner import Runner
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tracks = [{'position': i, 'spotify_id': 'fixture'+str(i), 'title': 'Fixture', 'artists_display': 'Artist', 'duration_ms': 60000} for i in [1,2,3]]
            rows = {'1': {'position': 1, 'spotify_id': 'fixture1', 'status': 'queued_pending', 'batch_id': 'old-batch', 'exists_in_other_library': True},
                    '2': {'position': 2, 'spotify_id': 'fixture2', 'status': 'pending', 'exists_in_other_library': True},
                    '3': {'position': 3, 'spotify_id': 'fixture3', 'status': 'completed_verified', 'download_verified': True, 'batch_id': 'finished-batch', 'exists_in_other_library': True}}
            (root/'progresso.json').write_text(json.dumps({'tracks': rows}))
            api = Mock()
            api.batch.side_effect = AssertionError('external library entry must not access old batch')
            matcher = Mock(side_effect=AssertionError('external library entry must not search'))
            result = Runner(root, tracks, {'automatic_download_enabled': True}, api=api, matcher=matcher, max_wait=0).run(download=True)
            self.assertEqual(result['tracks']['1']['status'], 'exists_in_other_library')
            self.assertEqual(result['tracks']['2']['status'], 'exists_in_other_library')
            self.assertEqual(result['tracks']['3']['status'], 'completed_verified')
            self.assertEqual(result['downloaded_verified'], 1)
            import csv
            with (root/'relatorio.csv').open(newline='') as stream:
                exported = list(csv.DictReader(stream))
            self.assertEqual(exported[0].get('exists_in_other_library'), 'True')
            self.assertEqual(exported[0].get('skip_download'), 'True')
            self.assertEqual(api.mock_calls, [])
            matcher.assert_not_called()

    def test_summary_counts_external_library_without_double_counting_downloads(self):
        from runner import Runner
        from pathlib import Path
        rows = {'1': {'status': 'completed_verified', 'download_verified': True, 'exists_in_other_library': True},
                '2': {'status': 'exists_in_other_library', 'exists_in_other_library': True},
                '3': {'status': 'pending'}}
        summary = Runner(Path('.'), [{}, {}, {}], {}).summary(rows)
        self.assertEqual(summary.get('already_in_external_library'), 2)
        self.assertEqual(summary.get('covered_count'), 2)
        self.assertEqual(summary['downloaded_verified'], 1)

if __name__ == '__main__':
    unittest.main()
