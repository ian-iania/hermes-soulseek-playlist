"""Offline tests of replacement eligibility; fixtures are not real searches."""
import importlib
import unittest

class FreshSourceTests(unittest.TestCase):
    def test_lossless_flac_can_replace_stalled_wav_without_lowering_resolution(self):
        old = {'username': 'stalled', 'format': 'WAV', 'source_file': {'bitDepth': 16, 'sampleRate': 44100}}
        new = {'username': 'available', 'filename': 'Artist - Track.flac', 'format': 'FLAC', 'size': 100,
               'source_file': {'bitDepth': 16, 'sampleRate': 44100}, 'rank': [1,-16,-44100,False,0,-100]}
        self.assertIsNotNone(importlib.util.find_spec('fresh_sources'), 'replacement selector must exist')
        result = importlib.import_module('fresh_sources').eligible_sources({'candidate': old}, [new])
        self.assertEqual(result, [new])

    def test_existing_lossless_source_is_not_silently_replaced_by_mp3(self):
        from fresh_sources import eligible_sources
        old = {'username': 'stalled', 'format': 'FLAC', 'source_file': {'bitDepth': 16, 'sampleRate': 44100}}
        lossy = {'username': 'other', 'format': 'MP3', 'source_file': {'bitRate': 320, 'isVariableBitRate': False}}
        self.assertEqual(eligible_sources({'candidate': old}, [lossy]), [])

    def test_current_attempted_and_historically_stalled_peers_are_excluded(self):
        from fresh_sources import eligible_sources
        record = {'candidate': {'username': 'old', 'format': 'MP3'},
                  'attempts': [{'candidate': {'username': 'tried'}}]}
        pool = [{'username': user, 'format': 'MP3'} for user in ['old','tried','blocked','fresh']]
        self.assertEqual([c['username'] for c in eligible_sources(record, pool, {'blocked'})], ['fresh'])

    def test_lossless_replacement_keeps_known_depth_and_sample_rate(self):
        from fresh_sources import eligible_sources
        old = {'username': 'old', 'format': 'FLAC', 'source_file': {'bitDepth': 24, 'sampleRate': 96000}}
        pool = [{'username': 'fresh', 'format': 'FLAC', 'source_file': {'bitDepth': bits, 'sampleRate': rate}}
                for bits,rate in [(16,44100),(24,44100),(24,96000),(32,192000)]]
        self.assertEqual(eligible_sources({'candidate': old}, pool), pool[2:])

if __name__ == '__main__':
    unittest.main()
