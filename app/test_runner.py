import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import runner


class ProtocolTests(unittest.TestCase):
    def test_enqueue_serializes_exact_payload_and_reads_exact_batch(self):
        self.assertTrue(hasattr(runner, 'ApiClient'), 'ApiClient missing')
        calls = []
        def transport(method, path, payload):
            calls.append((method, path, payload))
            return {'id': payload['id']} if method == 'POST' else {'id': path.rsplit('/', 1)[-1], 'files': []}
        api = runner.ApiClient(transport=transport)
        candidate = {'username': 'peer / x', 'filename': r'Music\song.wav', 'size': 123}
        result = api.enqueue(candidate, 'search-uuid', {'position': 2, 'spotify_id': 'abc'}, batch_id='batch-uuid')
        self.assertEqual(calls, [
            ('POST', 'transfers/downloads/batches', {
                'id': 'batch-uuid', 'searchId': 'search-uuid', 'username': 'peer / x',
                'files': [{'filename': r'Music\song.wav', 'size': 123}],
                'options': {'destination': 'Prog 2026/002', 'externalId': 'spotify:track:abc'}}),
            ('GET', 'transfers/downloads/batches/batch-uuid', None)])
        self.assertEqual(result['id'], 'batch-uuid')

    def test_enqueue_uses_the_configured_playlist_folder(self):
        calls = []
        def transport(method, path, payload):
            calls.append((method, path, payload))
            return {'id': payload['id']} if method == 'POST' else {'id': 'batch-uuid'}
        api = runner.ApiClient(transport=transport)
        api.playlist_folder = 'CSV Playlist'
        api.enqueue({'username': 'peer', 'filename': 'Track.mp3', 'size': 99}, 'search-id',
                    {'position': 2, 'spotify_id': 'track-id'}, batch_id='batch-uuid')
        self.assertEqual(calls[0][2]['options']['destination'], 'CSV Playlist/002')

    def test_runtime_local_transport_loads_only_api_key_and_sends_json_header_without_real_network(self):
        self.assertTrue(hasattr(runner, 'make_local_api'), 'runtime transport missing')
        calls = []
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return b'{"id":"batch-uuid","transfers":[]}'
        def opener(request, timeout):
            calls.append(request)
            self.assertEqual(timeout, 20)
            self.assertEqual(request.get_header('X-api-key'), 'fixture-key')
            self.assertTrue(request.full_url.startswith('http://127.0.0.1:5030/api/v0/'))
            return Response()
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'fixture.yml'
            config.write_text('unrelated: ignored\n        key: "fixture-key"\n')
            api = runner.make_local_api(config_path=config, opener=opener)
            api.enqueue({'username': 'p', 'filename': 'a.wav', 'size': 5}, 'sid',
                        {'position': 1, 'spotify_id': 'fixture'}, batch_id='batch-uuid')
            self.assertEqual([r.get_method() for r in calls], ['POST', 'GET'])
            self.assertEqual(json.loads(calls[0].data)['files'][0]['size'], 5)
            self.assertIsNone(calls[1].data)

    def test_search_waits_for_completion_before_reading_responses_and_saves_raw(self):
        self.assertTrue(hasattr(runner.ApiClient, 'search'), 'search missing')
        calls = []
        def transport(method, path, payload):
            calls.append((method, path, payload))
            if method == 'POST':
                self.assertEqual(payload['searchTimeout'], 15000)
                self.assertEqual(payload['fileLimit'], 20000)
                self.assertEqual(payload['responseLimit'], 50)
                return {'id': payload['id'], 'isComplete': False}
            return [{'username': 'peer', 'files': []}] if path.endswith('/responses') else {'isComplete': True}
        with tempfile.TemporaryDirectory() as temp:
            result = runner.ApiClient(transport).search('Artist Song', Path(temp) / '001-attempt1', sleep=lambda _: None, response_limit=50)
            self.assertEqual(result['responses'][0]['username'], 'peer')
            self.assertEqual(calls[-1][1], 'searches/' + result['id'] + '/responses')
            self.assertTrue(json.loads((Path(temp) / '001-attempt1-state.json').read_text())['isComplete'])
            self.assertEqual(json.loads((Path(temp) / '001-attempt1-responses.json').read_text()), result['responses'])


class AudioTests(unittest.TestCase):
    def test_real_mp3_requires_every_frame_cbr320_not_average_bitrate(self):
        self.assertTrue(hasattr(runner, 'verify_cbr320'), 'frame verification missing')
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            for mode, options in [('cbr', ['-b:a', '320k']), ('vbr', ['-q:a', '0'])]:
                path = Path(temp) / (mode + '.mp3')
                subprocess.run([runner.find_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                                'sine=frequency=997:duration=1', '-c:a', 'libmp3lame', *options, str(path)], check=True)
                if mode == 'cbr':
                    self.assertGreater(runner.verify_cbr320(path), 10)
                    info = runner.AudioValidator().validate(path, {'format': 'MP3', 'size': path.stat().st_size}, {'duration_ms': 1000})
                    self.assertEqual(info['format'], 'MP3')
                else:
                    with self.assertRaises(ValueError):
                        runner.verify_cbr320(path)

    def test_real_lossless_delivery_preserves_original_and_resumes_without_reconversion(self):
        self.assertTrue(hasattr(runner.AudioValidator, 'deliver'), 'delivery missing')
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'fixture.flac'
            subprocess.run([runner.find_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=997:duration=1', '-c:a', 'flac', '-sample_fmt', 's32',
                            '-ar', '48000', '-ac', '2', str(source)], check=True)
            track = {'position': 1, 'artists_display': 'Fixture / Artist', 'title': 'Test', 'duration_ms': 1000}
            candidate = {'format': 'FLAC', 'size': source.stat().st_size}
            profile = {'codec': 'pcm_s16le', 'sample_rate_hz': 44100, 'channels': 2}
            validator = runner.AudioValidator()
            result = validator.deliver(source, candidate, track, root / 'final', profile)
            self.assertTrue(source.is_file())
            self.assertTrue(result['converted'])
            self.assertEqual(result['final_audio']['codec'], 'pcm_s16le')
            self.assertEqual(result['final_audio']['sample_rate'], 44100)
            self.assertIn('triangular', result['conversion']['command'])
            before = Path(result['final_path']).stat().st_mtime_ns
            resumed = validator.deliver(source, candidate, track, root / 'final', profile, existing=result)
            self.assertEqual(Path(resumed['final_path']).stat().st_mtime_ns, before)
            self.assertEqual(result['final_sha256'], resumed['final_sha256'])

    def test_lossless_validation_uses_actual_codec_duration_resolution_and_decode(self):
        self.assertTrue(hasattr(runner, 'AudioValidator'), 'AudioValidator missing')
        track = {'duration_ms': 10000}
        stream = {'codec_type': 'audio', 'codec_name': 'pcm_s24le', 'sample_rate': '48000',
                  'channels': 2, 'bits_per_raw_sample': '24', 'duration': '10'}
        calls = []
        def command(args, **kwargs):
            calls.append(args)
            return type('Result', (), {'stdout': json.dumps({'streams': [stream], 'format': {'duration': '10'}})})()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'source.wav'
            path.write_bytes(b'fixture')
            validator = runner.AudioValidator(command=command)
            info = validator.validate(path, {'format': 'WAV', 'size': 7}, track)
            self.assertEqual(info['bits'], 24)
            self.assertTrue(any('-f' in args and 'null' in args for args in calls))
            for changes in ({'codec_name': 'mp3'}, {'duration': '30'}, {'sample_rate': '22050'}, {'bits_per_raw_sample': '8'}):
                original = stream.copy()
                stream.update(changes)
                with self.assertRaises(ValueError):
                    validator.validate(path, {'format': 'WAV', 'size': 7}, track)
                stream.clear()
                stream.update(original)
            with self.assertRaises(ValueError):
                validator.validate(path, {'format': 'WAV', 'size': 99}, track)


class RunnerTests(unittest.TestCase):
    def track(self, position=1):
        return {'position': position, 'spotify_id': 'fixture' + str(position), 'title': 'Fixture',
                'artists_display': 'Test Artist', 'duration_ms': 1000, 'version_requires_review': False}

    def test_source_path_uses_the_current_playlist_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'CSV Playlist'
            api = runner.ApiClient(lambda *_: None)
            batch = runner.Runner(root, [], {}, api=api, matcher=lambda *_: [])
            self.assertEqual(api.playlist_folder, root.name)
            candidate = {'filename': r'Music\Artist\Track.mp3'}
            result = batch.source_path(self.track(), candidate)
            self.assertEqual(result, root.parent / 'Downloads' / root.name / '001' / 'Track.mp3')

    def test_position_filter_scopes_a_pilot_without_dropping_catalog_records(self):
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp) / 'CSV Playlist', [self.track(1), self.track(2)], {})
            result = batch.run(positions=[2])
            self.assertEqual(result['counts'], {'not_selected': 1, 'dry_run': 1})
            self.assertEqual(result['tracks']['1']['status'], 'not_selected')
            self.assertEqual(result['tracks']['2']['status'], 'dry_run')

    def test_cached_search_queue_is_not_completion_and_resume_validates_real_audio(self):
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'playlist'
            (root / 'buscas').mkdir(parents=True)
            (root / 'buscas/001-state.json').write_text(json.dumps({'id': 'sid', 'isComplete': True}))
            (root / 'buscas/001-responses.json').write_text('[{"username":"fixture"}]')
            fixture = Path(temp) / 'fixture.wav'
            subprocess.run([runner.find_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=997:duration=1', '-c:a', 'pcm_s16le', '-ac', '2', str(fixture)], check=True)
            candidate = {'username': 'fixture', 'filename': r'Music\fixture.wav', 'size': fixture.stat().st_size,
                         'format': 'WAV', 'rank': [0, 0], 'length': 1, 'peer': {'files': ['large']}, 'source_file': {}}
            calls, complete = [], [False]
            def transport(method, path, payload):
                calls.append((method, path, payload))
                if method == 'POST':
                    return {'batch': {'id': payload['id']}, 'failures': []}
                return {'id': path.rsplit('/', 1)[-1], 'transfers': [dict(candidate, id='tid',
                        state='Completed, Succeeded' if complete[0] else 'Queued, Remotely', bytesTransferred=0)]}
            criteria = {'automatic_download_enabled': True, 'format_preference': ['WAV'],
                        'delivery': {'portable_copy_profile': {
                        'codec': 'pcm_s16le', 'sample_rate_hz': 44100, 'channels': 2}}}
            def create():
                return runner.Runner(root, [self.track()], criteria, api=runner.ApiClient(transport),
                                     matcher=lambda t, r: [candidate], max_wait=0)
            first = create().run(download=True)
            self.assertEqual(first['counts'], {'queued_pending': 1})
            self.assertEqual(first['downloaded_verified'], 0)
            self.assertEqual(sum(c[0] == 'POST' for c in calls), 1)
            self.assertFalse(any(c[1] == 'searches' for c in calls))
            self.assertNotIn('peer', first['tracks']['1']['candidate'])
            source_dir = Path(temp) / 'Downloads' / root.name / '001'
            source_dir.mkdir(parents=True)
            import shutil
            shutil.copyfile(fixture, source_dir / 'fixture.wav')
            complete[0] = True
            second = create().run(download=True)
            self.assertEqual(second['counts'], {'completed_verified': 1})
            self.assertEqual(second['downloaded_verified'], 1)
            self.assertEqual(second['tracks']['1']['acceptance_status'], 'audio_verified_device_profile_pending')
            self.assertFalse(second['tracks']['1']['device_compatibility_verified'])
            self.assertEqual(second['converted'], 1)
            self.assertEqual(sum(c[0] == 'POST' for c in calls), 1)
            saved = json.loads((root / 'progresso.json').read_text())
            self.assertEqual(saved['counts'], second['counts'])
            self.assertTrue((root / 'relatorio.csv').is_file())
            self.assertTrue((root / 'metadados/001.json').is_file())

    def test_broad_search_queries_strip_version_descriptors_and_add_title_only_fallback(self):
        self.assertTrue(hasattr(runner, 'build_search_queries'), 'broad query builder missing')
        track = dict(self.track(), title='Fascination Street - Remastered', artists=None,
                     artists_display='The Cure')
        self.assertEqual(runner.build_search_queries(track),
                         ['The Cure Fascination Street', 'Fascination Street'])
        accented = dict(self.track(), title='Rà-Àkõ-St', artists=None, artists_display='Lindstrøm')
        self.assertEqual(runner.build_search_queries(accented),
                         ['Lindstrøm Rà-Àkõ-St', 'Ra-Ako-St'])

    def test_broad_strategy_searches_without_format_suffix_and_keeps_policy_order(self):
        calls = []
        def candidate(username, filename, fmt, rank):
            return {'username': username, 'filename': filename, 'size': 100,
                    'format': fmt, 'rank': (rank,)}
        mp3 = candidate('peer', 'Test Artist - Fixture.mp3', 'MP3', 8)
        wav = candidate('peer', 'Test Artist - Fixture.wav', 'WAV', 0)
        flac = candidate('peer', 'Test Artist - Fixture.flac', 'FLAC', 1)
        aiff = candidate('other', 'Test Artist - Fixture.aiff', 'AIFF', 0)
        class Api:
            def search(self, query, prefix, **kwargs):
                calls.append(query)
                responses = ([mp3, wav, flac] if len(calls) == 1 else [dict(mp3), aiff])
                return {'id': 's' + str(len(calls)), 'state': {'isComplete': True},
                        'responses': responses}
        criteria = {'format_preference': ['MP3_CBR_320', 'WAV', 'AIFF'],
                    'search_query_strategy': 'broad_core_title'}
        track = dict(self.track(), title='Fixture - Extended Mix', artists=None)
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), [], criteria, api=Api(), matcher=lambda _, rows: rows)
            found = batch.find_candidates(track)
        self.assertEqual(calls, ['Test Artist Fixture', 'Fixture'])
        self.assertEqual([candidate['format'] for candidate in found], ['MP3', 'WAV', 'AIFF'])
        self.assertEqual([candidate['search_id'] for candidate in found], ['s1', 's1', 's2'])

    def test_broad_artist_core_strategy_uses_one_bounded_query_and_keeps_format_order(self):
        calls = []
        candidates = [
            {'username': 'peer', 'filename': 'Test Artist - Fixture.aiff', 'size': 100,
             'format': 'AIFF', 'rank': (0,)},
            {'username': 'peer', 'filename': 'Test Artist - Fixture.wav', 'size': 100,
             'format': 'WAV', 'rank': (1,)},
            {'username': 'peer', 'filename': 'Test Artist - Fixture.mp3', 'size': 100,
             'format': 'MP3', 'rank': (2,)},
        ]
        class Api:
            def search(self, query, prefix, **kwargs):
                calls.append((query, kwargs.get('response_limit')))
                return {'id': 's1', 'state': {'isComplete': True}, 'responses': candidates}
        criteria = {'format_preference': ['MP3_CBR_320', 'WAV', 'AIFF'],
                    'search_query_strategy': 'broad_artist_core', 'search_response_limit': 50}
        track = dict(self.track(), title='Fixture - Extended Mix', artists=None,
                     artists_display='Test Artist')
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), [], criteria, api=Api(), matcher=lambda _, rows: rows)
            found = batch.find_candidates(track)
        self.assertEqual(calls, [('Test Artist Fixture', 50)])
        self.assertEqual([candidate['format'] for candidate in found], ['MP3', 'WAV', 'AIFF'])

    def test_broad_strategy_does_not_reuse_cached_results_for_old_narrow_query(self):
        import json
        calls = []
        class Api:
            def search(self, query, prefix, **kwargs):
                calls.append(query)
                return {'id': 'fresh' + str(len(calls)), 'state': {'isComplete': True}, 'responses': []}
        criteria = {'format_preference': ['MP3_CBR_320', 'WAV', 'AIFF'],
                    'search_query_strategy': 'broad_core_title'}
        track = dict(self.track(), title='Fixture - Extended Mix')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root / 'buscas'
            cache.mkdir()
            (cache / '001-state.json').write_text(json.dumps(
                {'id': 'stale', 'isComplete': True, 'searchText': 'Test Artist Fixture mp3 320'}))
            (cache / '001-responses.json').write_text('[]')
            (cache / '001-request.json').write_text(json.dumps(
                {'searchText': 'Test Artist Fixture - Extended Mix mp3 320'}))
            batch = runner.Runner(root, [], criteria, api=Api(), matcher=lambda *_: [])
            batch.find_candidates(track)
        self.assertEqual(calls, ['Test Artist Fixture', 'Fixture'])

    def test_verified_first_seed_is_read_back_and_adopted_without_requeue_or_conversion(self):
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'playlist'
            source = Path(temp) / 'Downloads' / root.name / '001/fixture.flac'
            final = root / 'Prontas para Rekordbox/already verified.wav'
            source.parent.mkdir(parents=True)
            final.parent.mkdir(parents=True)
            subprocess.run([runner.find_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=997:duration=1', '-c:a', 'flac', '-ac', '2', str(source)], check=True)
            subprocess.run([runner.find_tool('ffmpeg'), '-v', 'error', '-i', str(source),
                            '-c:a', 'pcm_s16le', str(final)], check=True)
            candidate = {'format': 'FLAC', 'filename': r'Music\fixture.flac', 'size': source.stat().st_size,
                         'username': 'fixture', 'rank': [1]}
            seed = {'position': 1, 'batch_id': 'already-queued', 'candidate': candidate, 'search_id': 'sid',
                    'download_verified': True, 'validation_status': 'completed_verified', 'source_path': str(source),
                    'final_path': str(final), 'bit_perfect_pcm_verified': True}
            (root / 'primeiro_download.json').write_text(json.dumps(seed))
            calls = []
            def transport(method, path, payload):
                calls.append((method, path))
                self.assertEqual(method, 'GET')
                return {'id': 'already-queued', 'transfers': [dict(candidate, id='tid', state='Completed, Succeeded')]}
            before = final.stat().st_mtime_ns
            criteria = {'automatic_download_enabled': True, 'delivery': {'portable_copy_profile': {
                'codec': 'pcm_s16le', 'sample_rate_hz': 44100, 'channels': 2}}}
            batch = runner.Runner(root, [self.track()], criteria, api=runner.ApiClient(transport), matcher=lambda *a: [])
            result = batch.run(download=True)
            self.assertEqual(result['counts'], {'completed_verified': 1})
            self.assertEqual(calls, [('GET', 'transfers/downloads/batches/already-queued')])
            self.assertEqual(before, final.stat().st_mtime_ns)
            self.assertTrue(result['tracks']['1']['source_sha256'])

    def test_outstanding_cap_keeps_searching_all_tracks_and_finishes_with_honest_counts(self):
        tracks = [self.track(n) for n in range(1, 11)]
        searches, posts = [], []
        def transport(method, path, payload):
            if method == 'POST':
                posts.append(payload)
                return {'batch': {'id': payload['id']}}
            payload = next(p for p in posts if p['id'] == path.rsplit('/', 1)[-1])
            return {'id': payload['id'], 'transfers': [dict(payload['files'][0], state='Queued, Remotely', id='tid')]}
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), tracks, {'automatic_download_enabled': True},
                                  api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=0)
            def find(track):
                searches.append(track['position'])
                return [{'username': 'p', 'filename': str(track['position']) + '.wav', 'size': 1,
                         'format': 'WAV', 'rank': [0], 'search_id': 'sid'}]
            batch.find_candidates = find
            result = batch.run(download=True)
            self.assertEqual(len(posts), 8)
            self.assertEqual(searches, list(range(1, 11)))
            self.assertEqual(result['counts'], {'queued_pending': 8, 'ready_pending': 2})
            self.assertEqual(result['total'], sum(result['counts'].values()))
            self.assertEqual(result['downloaded_verified'], 0)

    def test_terminal_failure_retries_next_same_tier_but_never_degrades_a_valid_queue(self):
        posts = []
        def transport(method, path, payload):
            if method == 'POST':
                posts.append(payload)
                return {}
            batch = next(p for p in posts if p['id'] == path.rsplit('/', 1)[-1])
            failed = batch['username'] == 'first'
            return {'id': batch['id'], 'transfers': [dict(batch['files'][0], id='tid',
                    state='Completed, Errored' if failed else 'Queued, Remotely')]}
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), [self.track()], {'automatic_download_enabled': True},
                                  api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=0)
            batch.find_candidates = lambda t: [dict(username=peer, filename=peer + '.' + fmt.lower(),
                size=1, format=fmt, rank=[rank], search_id='sid')
                for peer, fmt, rank in [('first', 'WAV', 0), ('second', 'WAV', 0), ('third', 'FLAC', 1)]]
            result = batch.run(download=True)
            self.assertEqual([p['username'] for p in posts], ['first', 'second'])
            self.assertEqual(result['counts'], {'queued_pending': 1})
            self.assertEqual(result['tracks']['1']['candidate']['format'], 'WAV')
            self.assertEqual(len(result['tracks']['1']['attempts']), 2)

    def test_one_search_error_does_not_abort_other_tracks_or_leak_transport_details(self):
        tracks = [self.track(1), self.track(2), dict(self.track(3), version_requires_review=True)]
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), tracks, {'automatic_download_enabled': True},
                                  api=runner.ApiClient(lambda *a: None), matcher=lambda *a: [], max_wait=0)
            def find(track):
                if track['position'] == 1:
                    raise OSError('SECRET-DO-NOT-LOG')
                return []
            batch.find_candidates = find
            result = batch.run(download=True)
            self.assertEqual(result['counts'], {'search_error': 1, 'notfound': 1, 'needs_review': 1})
            self.assertNotIn('SECRET-DO-NOT-LOG', json.dumps(result))

    def test_soulseek_disconnection_stops_batch_and_keeps_tracks_pending(self):
        tracks = [self.track(1), self.track(2), self.track(3)]
        def transport(method, path, payload):
            if path == 'application':
                return {'server': {'isLoggedIn': False, 'state': 'Disconnected'}}
            raise runner.ApiError(409)
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), tracks, {'automatic_download_enabled': True},
                                  api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=60)
            searched = []
            def find(track):
                searched.append(track['position'])
                raise runner.ApiError(409)
            batch.find_candidates = find
            result = batch.run(download=True)
            self.assertEqual(searched, [1])  # parou na primeira falha, sem queimar a lista
            self.assertEqual(result['counts'], {'pending': 3})
            self.assertTrue(result['soulseek_disconnected'])
            self.assertNotIn('error_type', result['tracks']['1'])

    def test_disconnection_while_waiting_for_downloads_ends_the_round_early(self):
        candidate = {'username': 'peer', 'filename': r'Music\x.mp3', 'size': 10, 'format': 'MP3',
                     'rank': [0, 0], 'length': 1, 'peer': {}, 'source_file': {}}
        logged = [True]
        def transport(method, path, payload):
            if path == 'application':
                return {'server': {'isLoggedIn': logged[0]}}
            if method == 'POST':
                return {'batch': {'id': payload['id']}, 'failures': []}
            logged[0] = False  # o Mac dormiu logo depois de a faixa entrar na fila
            return {'id': path.rsplit('/', 1)[-1], 'transfers': [dict(candidate, id='t', state='Queued, Remotely',
                                                                       bytesTransferred=0)]}
        clock = [0.0]
        def sleep(seconds):
            clock[0] += max(seconds, 1)
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), [self.track()], {'automatic_download_enabled': True,
                                  'format_preference': ['MP3']}, api=runner.ApiClient(transport),
                                  matcher=lambda *a: [], clock=lambda: clock[0], sleep=sleep, max_wait=600)
            batch.find_candidates = lambda track: [candidate]
            result = batch.run(download=True)
            self.assertTrue(result['soulseek_disconnected'])
            self.assertLess(clock[0], 120)  # não esperou os 10 minutos
            self.assertEqual(result['counts'], {'queued_pending': 1})

    def test_logged_in_reads_slskd_state(self):
        self.assertTrue(runner.ApiClient(lambda *a: {'server': {'isLoggedIn': True}}).logged_in())
        self.assertFalse(runner.ApiClient(lambda *a: {'server': {'isLoggedIn': False}}).logged_in())
        def down(*a):
            raise runner.ApiError()
        self.assertFalse(runner.ApiClient(down).logged_in())
        self.assertIsNone(runner.ApiClient(lambda *a: None).logged_in())

    def test_stop_file_prevents_new_search_or_enqueue_and_preserves_pending(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'PARAR').touch()
            calls = []
            batch = runner.Runner(root, [self.track()], {'automatic_download_enabled': True},
                                  api=runner.ApiClient(lambda *a: calls.append(a)), matcher=lambda *a: [], max_wait=0)
            batch.find_candidates = lambda t: calls.append('search') or []
            result = batch.run(download=True)
            self.assertEqual(calls, [])
            self.assertEqual(result['counts'], {'pending': 1})

    def test_user_skip_download_prevents_polling_old_remote_batch(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            candidate = {'username': 'peer', 'filename': 'Music\\\\track.flac', 'size': 100,
                         'format': 'FLAC', 'length': 1, 'search_id': 'sid'}
            saved = {'tracks': {'1': {'position': 1, 'spotify_id': 'fixture1',
                    'status': 'queued_pending', 'skip_download': True,
                    'batch_id': 'old-batch', 'transfer_id': 'old-transfer',
                    'candidate': candidate, 'enqueue_confirmed': True}}}
            (root / 'progresso.json').write_text(json.dumps(saved))
            api = Mock()
            api.batch.return_value = {'id': 'old-batch', 'transfers': [dict(candidate,
                id='old-transfer', state='Queued, Remotely', bytesTransferred=0)]}
            matcher = Mock()
            result = runner.Runner(root, [self.track()], {'automatic_download_enabled': True},
                api=api, matcher=matcher, max_wait=0).run(download=True)
            self.assertEqual(result['tracks']['1']['status'], 'skipped_by_user')
            self.assertTrue(result['tracks']['1']['skip_download'])
            api.batch.assert_not_called()
            matcher.assert_not_called()

    def test_single_instance_lock_rejects_second_writer_and_releases_on_exception(self):
        self.assertTrue(hasattr(runner, 'single_instance'), 'flock missing')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with runner.single_instance(root):
                batch = runner.Runner(root, [], {'automatic_download_enabled': True}, api=object(), matcher=lambda *a: [])
                with self.assertRaises(RuntimeError):
                    batch.run(download=True)
                self.assertFalse((root / 'progresso.json').exists())
            with runner.single_instance(root):
                pass

    def test_completed_but_invalid_audio_is_not_counted_and_does_not_abort_batch(self):
        class InvalidAudio:
            def deliver(self, *args, **kwargs):
                raise ValueError('Codec real é mp3, não WAV')
        posts = []
        def transport(method, path, payload):
            if method == 'POST':
                posts.append(payload)
                return {}
            batch = next(p for p in posts if p['id'] == path.rsplit('/', 1)[-1])
            return {'id': batch['id'], 'transfers': [dict(batch['files'][0], state='Completed, Succeeded', id='tid')]}
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), [self.track()], {'automatic_download_enabled': True,
                'delivery': {'portable_copy_profile': {}}}, api=runner.ApiClient(transport), matcher=lambda *a: [],
                validator=InvalidAudio(), max_wait=0)
            batch.find_candidates = lambda t: [{'username': 'p', 'filename': 'bad.wav', 'size': 1,
                                               'format': 'WAV', 'rank': [0], 'search_id': 'sid'}]
            result = batch.run(download=True)
            self.assertEqual(result['counts'], {'validation_failed': 1})
            self.assertEqual(result['downloaded_verified'], 0)
            self.assertEqual(len(posts), 1)

    def test_lost_enqueue_response_persists_intent_and_resume_reads_same_batch_without_duplicate(self):
        posts, gets = [], []
        def transport(method, path, payload):
            if method == 'POST':
                posts.append(payload)
                raise OSError('connection closed after server accepted')
            gets.append(path)
            return {'id': posts[0]['id'], 'transfers': [dict(posts[0]['files'][0], state='Queued, Remotely')]}
        with tempfile.TemporaryDirectory() as temp:
            def create():
                batch = runner.Runner(Path(temp), [self.track()], {'automatic_download_enabled': True},
                    api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=0)
                batch.find_candidates = lambda t: [{'username': 'p', 'filename': 'a.wav', 'size': 1,
                                                    'format': 'WAV', 'rank': [0], 'search_id': 'sid'}]
                return batch
            first = create().run(download=True)
            self.assertEqual(first['counts'], {'queued_pending': 1})
            second = create().run(download=True)
            self.assertEqual(len(posts), 1)
            self.assertEqual(gets, ['transfers/downloads/batches/' + posts[0]['id']])
            self.assertEqual(second['tracks']['1']['batch_id'], posts[0]['id'])

    def test_transfer_read_failure_stays_pending_and_does_not_abort_later_track(self):
        tracks = [self.track(1), self.track(2)]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            candidate = {'username': 'p', 'filename': 'a.wav', 'size': 1, 'format': 'WAV', 'search_id': 'sid'}
            (root / 'progresso.json').write_text(json.dumps({'tracks': {'1': {
                'position': 1, 'spotify_id': 'fixture1', 'status': 'queued_pending',
                'batch_id': 'bid', 'candidate': candidate}}}))
            def transport(*args): raise runner.ApiError(503)
            batch = runner.Runner(root, tracks, {'automatic_download_enabled': True},
                api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=0)
            batch.find_candidates = lambda t: []
            result = batch.run(download=True)
            self.assertEqual(result['counts'], {'queued_pending': 1, 'notfound': 1})
            self.assertEqual(result['tracks']['1']['error_type'], 'ApiError')

    def test_sigterm_requests_graceful_stop_and_restores_handler(self):
        import signal
        previous = signal.getsignal(signal.SIGTERM)
        seen = []
        def work(batch, download=False, limit=None, positions=None):
            handler = signal.getsignal(signal.SIGTERM)
            self.assertTrue(callable(handler), 'SIGTERM handler must be installed')
            handler(signal.SIGTERM, None)
            seen.append(batch.stopped)
            return {'counts': {}, 'tracks': {}, 'total': 0}
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), [], {'automatic_download_enabled': True})
            with patch.object(runner.Runner, '_run', work):
                batch.run(download=True)
            self.assertEqual(seen, [True])
            self.assertEqual(signal.getsignal(signal.SIGTERM), previous)
            with runner.single_instance(Path(temp)):
                pass

    def test_resume_pre_post_crash_replays_same_uuid_only_after_definitive_404(self):
        calls = []
        candidate = {'username': 'p', 'filename': 'a.wav', 'size': 1, 'format': 'WAV', 'search_id': 'sid'}
        def transport(method, path, payload):
            calls.append((method, path, payload))
            if len(calls) == 1:
                raise runner.ApiError(404)
            if method == 'POST':
                return {}
            return {'id': 'durable-id', 'transfers': [dict(candidate, state='Queued, Remotely')]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'progresso.json').write_text(json.dumps({'tracks': {'1': {
                'position': 1, 'spotify_id': 'fixture1', 'status': 'enqueue_intent',
                'batch_id': 'durable-id', 'candidate': candidate, 'candidates': [candidate]}}}))
            batch = runner.Runner(root, [self.track()], {'automatic_download_enabled': True},
                                  api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=0)
            result = batch.run(download=True)
            self.assertEqual([c[0] for c in calls], ['GET', 'POST', 'GET'])
            self.assertEqual(calls[1][2]['id'], 'durable-id')
            self.assertEqual(result['counts'], {'queued_pending': 1})

    def test_only_completed_verified_status_counts_even_when_stale_flags_exist(self):
        batch = runner.Runner(Path('.'), [self.track(1), self.track(2)], {})
        result = batch.summary({'1': {'status': 'queued_pending', 'download_verified': True, 'converted': True},
                                '2': {'status': 'needs_review', 'download_verified': True, 'converted': True}})
        self.assertEqual(result['downloaded_verified'], 0)
        self.assertEqual(result['converted'], 0)

    def test_automatic_authorization_requires_json_boolean_true_not_truthy_values(self):
        with tempfile.TemporaryDirectory() as temp:
            for value in ('true', 'false', 1, None, False):
                batch = runner.Runner(Path(temp), [], {'automatic_download_enabled': value},
                                      api=object(), matcher=lambda *a: [])
                with self.assertRaises(PermissionError):
                    batch.run(download=True)

    def test_untracked_existing_original_is_never_overwritten_by_new_download(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'playlist'
            source = Path(temp) / 'Downloads' / root.name / '001/a.wav'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'preserve this original')
            calls = []
            batch = runner.Runner(root, [self.track()], {'automatic_download_enabled': True},
                api=runner.ApiClient(lambda *a: calls.append(a)), matcher=lambda *a: [], max_wait=0)
            batch.find_candidates = lambda t: [{'username': 'p', 'filename': r'Music\a.wav', 'size': 99,
                                               'format': 'WAV', 'rank': [0], 'search_id': 'sid'}]
            result = batch.run(download=True)
            self.assertEqual(calls, [])
            self.assertEqual(source.read_bytes(), b'preserve this original')
            self.assertEqual(result['counts'], {'local_conflict': 1})

    def test_seed_batch_missing_from_server_never_requeues_previously_verified_first_file(self):
        calls = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seed = {'position': 1, 'batch_id': 'existing', 'search_id': 'sid', 'download_verified': True,
                    'final_path': str(root / 'Prontas para Rekordbox/existing.wav'),
                    'candidate': {'username': 'p', 'filename': 'a.flac', 'size': 1, 'format': 'FLAC'}}
            (root / 'primeiro_download.json').write_text(json.dumps(seed))
            def transport(method, path, payload):
                calls.append(method)
                raise runner.ApiError(404)
            batch = runner.Runner(root, [self.track()], {'automatic_download_enabled': True},
                api=runner.ApiClient(transport), matcher=lambda *a: [], max_wait=0)
            result = batch.run(download=True)
            self.assertEqual(calls, ['GET'])
            self.assertEqual(result['counts'], {'queued_pending': 1})

    def test_default_is_offline_dry_run_and_explicit_download_requires_config_authorization(self):
        self.assertTrue(hasattr(runner, 'Runner'), 'Runner missing')
        tracks = [self.track(1), dict(self.track(2), version_requires_review=True)]
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp), tracks, {'automatic_download_enabled': False})
            result = batch.run()
            self.assertEqual(result['counts'], {'dry_run': 1, 'needs_review': 1})
            self.assertEqual(result['total'], 2)
            self.assertFalse((Path(temp) / 'progresso.json').exists())
            with self.assertRaises(PermissionError):
                batch.run(download=True)


class CliTests(unittest.TestCase):
    def test_cli_dry_run_never_loads_credentials_or_creates_api(self):
        self.assertTrue(hasattr(runner, 'main'), 'CLI missing')
        from contextlib import redirect_stdout
        import io
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tracks = [{'position': n, 'spotify_id': str(n), 'title': 'fixture'} for n in range(1, 4)]
            (root / 'playlist.json').write_text(json.dumps({'tracks': tracks}))
            (root / 'criterios_busca.json').write_text(json.dumps({'automatic_download_enabled': False}))
            output = io.StringIO()
            def forbidden():
                self.fail('Dry run must not read credentials or construct API')
            with redirect_stdout(output):
                code = runner.main(['--root', str(root), '--limit', '1'], api_factory=forbidden)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output.getvalue())['counts'], {'dry_run': 1, 'not_selected': 2})
            self.assertFalse((root / 'progresso.json').exists())


class OutputDirAndCancelTests(unittest.TestCase):
    def track(self):
        return {'position': 1, 'spotify_id': 'fixture1', 'title': 'Fixture',
                'artists_display': 'Test Artist', 'duration_ms': 1000, 'version_requires_review': False}

    def test_validated_file_goes_to_the_user_chosen_folder(self):
        seen = []
        class RecordingValidator:
            def deliver(self, source, candidate, track, output_dir, profile, existing=None):
                seen.append(Path(output_dir))
                return {'final_path': str(Path(output_dir) / 'x.wav'), 'converted': False}
        posts = []
        def transport(method, path, payload):
            if method == 'POST':
                posts.append(payload)
                return {}
            batch = next(p for p in posts if p['id'] == path.rsplit('/', 1)[-1])
            return {'id': batch['id'], 'transfers': [dict(batch['files'][0], state='Completed, Succeeded', id='tid')]}
        with tempfile.TemporaryDirectory() as temp:
            chosen = Path(temp) / 'Minhas Musicas' / 'Playlist'
            batch = runner.Runner(Path(temp) / 'Playlist', [self.track()], {'automatic_download_enabled': True,
                'output_dir': str(chosen), 'delivery': {'portable_copy_profile': {}}},
                api=runner.ApiClient(transport), matcher=lambda *a: [], validator=RecordingValidator(), max_wait=0)
            batch.find_candidates = lambda t: [{'username': 'p', 'filename': 'a.wav', 'size': 1,
                                               'format': 'WAV', 'rank': [0], 'search_id': 'sid'}]
            result = batch.run(download=True)
            self.assertEqual(result['counts'], {'completed_verified': 1})
            self.assertEqual(seen, [chosen])

    def test_default_output_stays_inside_the_playlist_and_relative_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'Playlist'
            self.assertEqual(runner.Runner(root, [], {}).output_dir, root / 'Prontas para Rekordbox')
            with self.assertRaises(ValueError):
                runner.Runner(root, [], {'output_dir': 'relativa'})

    def test_cancel_removes_one_transfer_with_escaped_user(self):
        calls = []
        api = runner.ApiClient(lambda method, path, payload: calls.append((method, path, payload)))
        api.cancel('user / name', '0f8fad5b-d9cb-469f-a165-70867728950e')
        self.assertEqual(calls, [('DELETE', 'transfers/downloads/user%20%2F%20name/'
                                  '0f8fad5b-d9cb-469f-a165-70867728950e?remove=true', None)])


if __name__ == '__main__':
    unittest.main()


class FindToolTests(unittest.TestCase):
    def test_env_var_wins_then_user_folder_then_homebrew(self):
        with tempfile.TemporaryDirectory() as temp:
            tool = Path(temp) / 'ffmpeg'
            tool.write_text('#!/bin/sh\n')
            tool.chmod(0o755)
            with patch.dict(os.environ, {'SOULSEEK_FFMPEG': str(tool)}):
                self.assertEqual(runner.find_tool('ffmpeg'), str(tool))
            user = Path(temp) / 'home'
            (user / 'ffmpeg').mkdir(parents=True)
            (user / 'ffmpeg' / 'ffprobe').write_text('#!/bin/sh\n')
            (user / 'ffmpeg' / 'ffprobe').chmod(0o755)
            with patch.object(runner, 'USER_TOOLS', user), patch.dict(os.environ, {}, clear=False):
                os.environ.pop('SOULSEEK_FFPROBE', None)
                self.assertEqual(runner.find_tool('ffprobe'), str(user / 'ffmpeg' / 'ffprobe'))

    def test_missing_everywhere_falls_back_to_homebrew_path(self):
        with patch.object(runner, 'USER_TOOLS', Path('/nao/existe')), patch.object(runner.shutil, 'which', return_value=None), \
                patch.object(runner.os.path, 'isfile', return_value=False):
            self.assertEqual(runner.find_tool('ffprobe'), '/opt/homebrew/bin/ffprobe')

