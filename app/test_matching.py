"""Offline contract tests for conservative Soulseek matching."""
import importlib
import unittest


class MatchingTests(unittest.TestCase):
    def track(self, **updates):
        value = dict(title='Slow Escape - Original', artists_display='Hobin Rude',
                     artists=[{'name': 'Hobin Rude'}], duration_ms=418512,
                     version_requires_review=False)
        value.update(updates)
        return value

    def file(self, **updates):
        value = dict(filename=r'Music\Hobin Rude\01 - Slow Escape.flac',
                     extension='', bitRate=1024, length=419, size=42000000,
                     isLocked=False)
        value.update(updates)
        return value

    def peer(self, files=None, **updates):
        value = dict(username='listener', uploadSpeed=100000,
                     hasFreeUploadSlot=True, queueLength=0,
                     files=[self.file()] if files is None else files, lockedFiles=[])
        value.update(updates)
        return value

    def match(self, track=None, responses=None):
        self.assertIsNotNone(importlib.util.find_spec('matching'), 'matcher must exist')
        return importlib.import_module('matching').candidates(
            self.track() if track is None else track,
            [self.peer()] if responses is None else responses)

    def test_valid_flac_retains_source_metadata(self):
        peer = self.peer()
        results = self.match(responses=[peer])
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(set(result), {'username', 'filename', 'size', 'format',
                                       'length', 'rank', 'source_file', 'peer'})
        self.assertEqual(result['format'], 'FLAC')
        self.assertIs(result['source_file'], peer['files'][0])
        self.assertIs(result['peer'], peer)

    def test_rejects_unusable_file_metadata(self):
        for field, value in [('size', 0), ('size', None), ('size', -1),
                             ('length', None), ('length', 0),
                             ('isLocked', True)]:
            with self.subTest(field=field, value=value):
                self.assertEqual(self.match(responses=[self.peer([self.file(**{field: value})])]), [])

    def test_duration_tolerance_is_fixed_six_seconds(self):
        for length, accepted in [(412.512, True), (424.512, True),
                                 (412.511, False), (424.513, False)]:
            with self.subTest(length=length):
                self.assertEqual(bool(self.match(responses=[self.peer([self.file(length=length)])])), accepted)
        self.assertEqual(self.match(track=self.track(duration_ms=None)), [])

    def test_review_flag_prevents_automatic_selection(self):
        self.assertEqual(self.match(track=self.track(title='Slow Escape (Mixed)', version_requires_review=True)), [])

    def test_filename_must_have_exact_title_and_version(self):
        for name, accepted in [
                ('Slow Escape', True), ('Slow Escape (Original)', True),
                ('Slow Escape (Original Mix)', True),
                ('Slow Escape (Rolasoul Remix)', False),
                ('Slow Escape (Extended Edit)', False), ('Slow Escape (Radio Edit)', False),
                ('Slow Escape (Live)', False), ('Slow Escape (Mixed)', False),
                ('Slow Escape Sessions', False), ('Slow Escape Album Pack', False),
                ('Other Track', False)]:
            with self.subTest(name=name):
                file = self.file(filename='Music/Hobin Rude/Slow Escape/' + name + '.flac')
                self.assertEqual(bool(self.match(responses=[self.peer([file])])), accepted)

    def test_artist_must_match_primary_name_in_path(self):
        for filename in ['Music/Other Artist/Slow Escape.flac',
                         'Music/NotHobin Rude/Slow Escape.flac',
                         'Music/Hobin Rudely/Slow Escape.flac']:
            with self.subTest(filename=filename):
                self.assertEqual(self.match(responses=[self.peer([self.file(filename=filename)])]), [])

    def test_artist_prefix_and_exact_remix(self):
        track = self.track(title='Roots - Gai Barone Remix')
        for name, accepted in [('Hobin Rude - Roots (Gai Barone Remix)', True),
                               ('Hobin Rude - Roots (Other Remix)', False),
                               ('Hobin Rude - Roots', False),
                               ('Hobin Rude - Roots (Gai Barone Remix Extended Edit)', False)]:
            with self.subTest(name=name):
                self.assertEqual(bool(self.match(track, [self.peer([self.file(filename=name+'.flac')])])), accepted)

    def test_unicode_accents_punctuation_and_case(self):
        for artist, filename in [('Ben Böhmer', 'BEN BOHMER – Déjà Vu'),
                                 ('Mees Salomé', 'MEES SALOME — Deja Vu'),
                                 ('D-Nox', 'D Nox - Deja Vu')]:
            with self.subTest(artist=artist):
                track = self.track(title='Déjà Vu', artists=[{'name': artist}])
                self.assertEqual(len(self.match(track, [self.peer([self.file(filename=filename+'.FLAC')])])), 1)

    def test_artist_links_preferred_with_display_fallback(self):
        file = self.file(filename='Music/Cristoph/Alone.flac')
        track = self.track(title='Alone', artists_display='Cristoph, FEMME', artists=[])
        self.assertEqual(len(self.match(track, [self.peer([file])])), 1)
        track['artists'] = [{'name': 'Other Artist'}]
        self.assertEqual(self.match(track, [self.peer([file])]), [])
        track['artists'] = [{'name': 'Cristoph'}, {'name': 'FEMME'}]
        file['filename'] = 'Cristoph, FEMME - Alone.flac'
        self.assertEqual(len(self.match(track, [self.peer([file])])), 1)

    def test_rejects_dangerous_path_segments(self):
        for filename in [r'Hobin Rude\..\Slow Escape.flac',
                         'Hobin Rude/./Slow Escape.flac',
                         'Hobin Rude/%2e%2e/Slow Escape.flac',
                         'Hobin Rude/.. /Slow Escape.flac',
                         'Hobin Rude/\x00/Slow Escape.flac']:
            with self.subTest(filename=filename):
                self.assertEqual(self.match(responses=[self.peer([self.file(filename=filename)])]), [])

    def test_formats_derived_from_filename_in_priority_order(self):
        files = [self.file(filename='Music/Hobin Rude/Slow Escape.'+ext, bitRate=320)
                 for ext in ['mp3', 'm4a', 'aif', 'flac', 'wav', 'aiff', 'txt', 'zip', 'mp4']]
        result = self.match(responses=[self.peer(files)])
        self.assertEqual([c['format'] for c in result], ['WAV', 'FLAC', 'AIFF', 'AIFF', 'ALAC', 'MP3'])
        self.assertEqual([c['rank'] for c in result], sorted(c['rank'] for c in result))

    def test_mp3_requires_320_and_no_explicit_vbr(self):
        for bitrate, vbr, accepted in [(256, False, False), (None, False, False),
                                       (320, True, False), (320, False, True),
                                       (320, None, True)]:
            with self.subTest(bitrate=bitrate, vbr=vbr):
                file = self.file(filename='Hobin Rude - Slow Escape.mp3', bitRate=bitrate)
                if vbr is not None:
                    file['isVariableBitRate'] = vbr
                self.assertEqual(bool(self.match(responses=[self.peer([file])])), accepted)

    def test_duplicate_peer_filename_removed_but_other_peers_retained(self):
        file = self.file()
        result = self.match(responses=[self.peer([file, dict(file)]), self.peer(username='other'), self.peer()])
        self.assertEqual(len(result), 2)
        self.assertEqual({c['username'] for c in result}, {'listener', 'other'})

    def test_ranking_uses_known_bits_sample_rate_not_bitrate(self):
        peers = [self.peer(username='unknown', files=[self.file(bitRate=9999)]),
                 self.peer(username='16bit', files=[self.file(bitDepth=16, sampleRate=44100)]),
                 self.peer(username='24low', files=[self.file(bitDepth=24, sampleRate=44100)]),
                 self.peer(username='24high', files=[self.file(bitDepth=24, sampleRate=96000, bitRate=500)])]
        self.assertEqual([c['username'] for c in self.match(responses=peers)],
                         ['24high', '24low', '16bit', 'unknown'])

    def test_ranking_favors_free_slot_then_short_queue_then_speed(self):
        peers = [self.peer(username='busy', hasFreeUploadSlot=False, queueLength=0),
                 self.peer(username='queued', queueLength=4),
                 self.peer(username='slow', queueLength=1, uploadSpeed=10),
                 self.peer(username='fast', queueLength=1, uploadSpeed=100)]
        self.assertEqual([c['username'] for c in self.match(responses=peers)],
                         ['fast', 'slow', 'queued', 'busy'])

    def test_invalid_numeric_metadata_fails_closed(self):
        for field in ['size', 'length']:
            for value in ['419', True, float('nan'), float('inf')]:
                with self.subTest(field=field, value=value):
                    try:
                        result = self.match(responses=[self.peer([self.file(**{field: value})])])
                    except (TypeError, ValueError) as exc:
                        self.fail('invalid metadata must be rejected, not raise: '+str(exc))
                    self.assertEqual(result, [])
        for duration in [True, '418512', float('nan'), float('inf')]:
            with self.subTest(duration=duration):
                try:
                    result = self.match(track=self.track(duration_ms=duration))
                except (TypeError, ValueError) as exc:
                    self.fail('invalid duration must be rejected, not raise: '+str(exc))
                self.assertEqual(result, [])

    def test_original_marker_cannot_hide_conflicting_version(self):
        track = self.track(title='Roots - Gai Barone Remix')
        file = self.file(filename='Hobin Rude - Roots (Gai Barone Remix) (Original Mix).flac')
        self.assertEqual(self.match(track, [self.peer([file])]), [])

    def test_missing_filename_or_identity_is_rejected(self):
        for filename in [None, '', 123]:
            with self.subTest(filename=filename):
                try:
                    result = self.match(responses=[self.peer([self.file(filename=filename)])])
                except (TypeError, AttributeError) as exc:
                    self.fail('missing filename must be rejected: '+str(exc))
                self.assertEqual(result, [])
        for username in [None, '']:
            with self.subTest(username=username):
                self.assertEqual(self.match(responses=[self.peer(username=username)]), [])

    def test_unknown_ranking_metadata_sorts_last_without_crashing(self):
        peers = [self.peer(username='unknown', queueLength=None, uploadSpeed='fast',
                           files=[self.file(bitDepth='24', sampleRate=float('nan'))]),
                 self.peer(username='known', files=[self.file(bitDepth=16, sampleRate=44100)])]
        try:
            result = self.match(responses=peers)
        except (TypeError, ValueError) as exc:
            self.fail('unknown rank values must not raise: '+str(exc))
        self.assertEqual([c['username'] for c in result], ['known', 'unknown'])

    def test_credited_collaborators_can_exclude_remixer_from_artist_prefix(self):
        track = self.track(title='Boundaries - Callecat Remix', artists=[
            {'name': 'Gai Barone'}, {'name': 'Tiefstone'}, {'name': 'Callecat'}])
        valid = self.file(filename='Gai Barone & Tiefstone - Boundaries (Callecat Remix).flac')
        self.assertEqual(len(self.match(track, [self.peer([valid])])), 1)
        wrong = self.file(filename='Gai Barone & Tiefstone - Boundaries (Other Remix).flac')
        self.assertEqual(self.match(track, [self.peer([wrong])]), [])
        unknown = self.file(filename='Gai Barone & Unrelated - Boundaries (Callecat Remix).flac')
        self.assertEqual(self.match(track, [self.peer([unknown])]), [])

    def test_null_artist_links_falls_back_to_display(self):
        track = self.track(artists=None)
        try:
            result = self.match(track)
        except TypeError as exc:
            self.fail('null artist links from the real catalog must not raise: ' + str(exc))
        self.assertEqual(len(result), 1)

    def test_playlist_policy_prioritizes_mp3_320_then_wav_aiff_only(self):
        module = importlib.import_module('matching')
        self.assertTrue(hasattr(module, 'playlist_candidates'), 'playlist policy matcher missing')
        files = [
            self.file(filename='Music/Hobin Rude/Slow Escape.wav'),
            self.file(filename='Music/Hobin Rude/Slow Escape.flac'),
            self.file(filename='Music/Hobin Rude/Slow Escape.aiff'),
            self.file(filename='Music/Hobin Rude/Slow Escape.mp3', bitRate=320, isVariableBitRate=False),
            self.file(filename='Music/Hobin Rude/Slow Escape.m4a'),
        ]
        result = module.playlist_candidates(self.track(), [self.peer(files)],
                                            ['MP3_CBR_320', 'WAV', 'AIFF'])
        self.assertEqual([candidate['format'] for candidate in result], ['MP3', 'WAV', 'AIFF'])

    def test_playlist_policy_rejects_unknown_formats(self):
        module = importlib.import_module('matching')
        self.assertTrue(hasattr(module, 'format_order'), 'format policy parser missing')
        with self.assertRaises(ValueError):
            module.format_order(['MP3_CBR_320', 'AAC'])

    def test_repeated_unicode_punctuation_normalizes_to_one_boundary(self):
        file = self.file(filename='Hobin__Rude — Slow___Escape.flac')
        self.assertEqual(len(self.match(responses=[self.peer([file])])), 1)


if __name__ == '__main__':
    unittest.main()
