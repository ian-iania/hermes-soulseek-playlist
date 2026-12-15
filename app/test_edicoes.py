"""Editar/excluir faixas e o que muda no runner e no matching para o YouTube."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

import edicoes
import matching
import runner


def yt_track(position, title='Wrong Way', artists=('Ark',), review=False, **extra):
    value = {'position': position, 'source': 'youtube', 'source_id': f'vid{position:08d}', 'title': title,
             'artists': [{'name': a} for a in artists], 'artists_display': ', '.join(artists),
             'duration_ms': 300000, 'duration_tolerance_ms': 15000, 'version_requires_review': review,
             'review_reason': 'sem_artista' if review else None}
    value.update(extra)
    return value


def make(temp, tracks, records=None):
    root = Path(temp) / 'Lista'
    root.mkdir()
    (root / 'playlist.json').write_text(json.dumps({'source': 'youtube', 'tracks': tracks}))
    (root / 'criterios_busca.json').write_text(json.dumps({'automatic_download_enabled': True}))
    if records is not None:
        (root / 'progresso.json').write_text(json.dumps({'tracks': records}))
    return root


def read(root, name):
    return json.loads((root / name).read_text())


class EditTests(unittest.TestCase):
    def test_edit_renames_resets_the_track_and_archives_old_searches(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1, 'got house?', (), review=True)], {
                '1': {'position': 1, 'source_id': 'vid00000001', 'status': 'notfound', 'retry_count': 2,
                      'next_retry_at': 5, 'candidates': [], 'first_failed_at': 1}})
            (root / 'buscas').mkdir()
            (root / 'buscas' / '001-attempt1-responses.json').write_text('[]')
            op = {'op': 'editar', 'position': 1, 'artists': ['Diamond Dancer'], 'title': 'Got House'}
            edicoes.check(root, op)
            edicoes.request(root, op)
            result = edicoes.apply(root, now=100)
            self.assertEqual(result['aplicados'], [{'position': 1, 'op': 'editar'}])
            track = read(root, 'playlist.json')['tracks'][0]
            self.assertEqual((track['title'], track['artists_display'], track['version_requires_review']),
                             ('Got House', 'Diamond Dancer', False))
            self.assertEqual(track['edit_history'][0]['title'], 'got house?')
            self.assertTrue(track['edited_by_user'])
            record = read(root, 'progresso.json')['tracks']['1']
            self.assertEqual((record['status'], record['source_id'], record['retry_count']), ('pending', 'vid00000001', 2))
            self.assertNotIn('next_retry_at', record)
            self.assertFalse((root / 'buscas' / '001-attempt1-responses.json').exists())  # não reaproveita a busca antiga
            self.assertEqual(len(list((root / 'buscas' / 'historico').iterdir())), 1)
            self.assertFalse((root / edicoes.EDIT_REQUEST_FILE).exists())

    def test_cannot_edit_ready_or_downloading_tracks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1), yt_track(2)], {
                '1': {'position': 1, 'source_id': 'vid00000001', 'status': 'completed_verified'},
                '2': {'position': 2, 'source_id': 'vid00000002', 'status': 'downloading', 'batch_id': 'b'}})
            for position, message in ((1, 'pronta'), (2, 'baixando')):
                with self.assertRaises(ValueError) as ctx:
                    edicoes.check(root, {'op': 'editar', 'position': position})
                self.assertIn(message, str(ctx.exception))

    def test_input_is_validated(self):
        self.assertEqual(edicoes.clean_input(' A ,  B  C ', '  Faixa   X '), (['A', 'B C'], 'Faixa X'))
        for artists, title in (('', 'T'), ('A', ''), ('A', 'x' * 201), ('A\x00', 'T'), (None, 'T')):
            with self.assertRaises(ValueError):
                edicoes.clean_input(artists, title)

    def test_pending_request_waits_while_the_runner_holds_the_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1)])
            edicoes.request(root, {'op': 'excluir', 'position': 1})
            with runner.single_instance(root):
                with self.assertRaises(RuntimeError):
                    edicoes.apply(root)
            self.assertEqual(edicoes.pending_positions(root), {1})
            edicoes.apply(root)
            self.assertEqual(edicoes.pending_positions(root), set())


class DeleteTests(unittest.TestCase):
    def test_confirmation_word(self):
        for word in ('excluir', ' Excluir ', 'EXCLUIR'):
            self.assertTrue(edicoes.confirmed(word))
        for word in ('', 'sim', 'excluir já', None, 1):
            self.assertFalse(edicoes.confirmed(word))

    def test_delete_keeps_positions_and_marks_the_track_skipped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1), yt_track(2)], {
                '1': {'position': 1, 'source_id': 'vid00000001', 'status': 'completed_verified', 'final_path': '/x.wav'},
                '2': {'position': 2, 'source_id': 'vid00000002', 'status': 'notfound', 'next_retry_at': 9}})
            edicoes.request(root, {'op': 'excluir', 'position': 1})
            edicoes.request(root, {'op': 'excluir', 'position': 2})
            edicoes.apply(root, now=50)
            tracks = read(root, 'playlist.json')['tracks']
            self.assertEqual([t['position'] for t in tracks], [1, 2])
            self.assertTrue(all(t['excluded'] for t in tracks))
            records = read(root, 'progresso.json')['tracks']
            self.assertEqual(records['1']['status'], 'completed_verified')  # arquivo pronto continua pronto
            self.assertEqual((records['2']['status'], records['2']['skip_download']), ('skipped_by_user', True))
            self.assertNotIn('next_retry_at', records['2'])

    def test_delete_before_first_run_creates_a_record_old_runners_respect(self):
        with tempfile.TemporaryDirectory() as temp:
            spotify = {'position': 1, 'spotify_id': 'A' * 22, 'title': 'T', 'artists_display': 'A', 'duration_ms': 1000}
            root = make(temp, [spotify, dict(spotify, position=2, spotify_id='B' * 22)])
            edicoes.request(root, {'op': 'excluir', 'position': 2})
            edicoes.apply(root)
            records = read(root, 'progresso.json')['tracks']
            self.assertEqual(list(records), ['2'])
            self.assertEqual((records['2']['spotify_id'], records['2']['skip_download']), ('B' * 22, True))

    def test_delete_cancels_an_active_download(self):
        cancelled = []

        class Api:
            def cancel(self, username, transfer_id):
                cancelled.append((username, transfer_id))
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1)], {'1': {'position': 1, 'source_id': 'vid00000001', 'status': 'downloading',
                                                    'batch_id': 'b', 'transfer_id': 't', 'candidate': {'username': 'u'}}})
            edicoes.request(root, {'op': 'excluir', 'position': 1})
            edicoes.apply(root, api=Api())
            self.assertEqual(cancelled, [('u', 't')])
            self.assertEqual(read(root, 'progresso.json')['tracks']['1']['status'], 'skipped_by_user')


class RunnerYoutubeTests(unittest.TestCase):
    def test_identity_external_id_and_report_use_source_id(self):
        track = yt_track(3)
        self.assertEqual(runner.track_identity(track), ('source_id', 'vid00000003'))
        self.assertEqual(runner.external_id(track), 'youtube:video:vid00000003')
        self.assertEqual(runner.external_id({'spotify_id': 'abc'}), 'spotify:track:abc')
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp) / 'L', [track], {})
            batch.records = {'3': {'position': 3, 'source_id': 'vid00000003', 'status': 'pending'}}
            batch.save()
            with (Path(temp) / 'L' / 'relatorio.csv').open() as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row['source_id'], 'vid00000003')

    def test_spotify_report_columns_are_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            batch = runner.Runner(Path(temp) / 'L', [], {})
            batch.records = {'1': {'position': 1, 'spotify_id': 'x', 'status': 'pending'}}
            batch.save()
            header = (Path(temp) / 'L' / 'relatorio.csv').read_text().splitlines()[0]
            self.assertEqual(header, 'position,spotify_id,status,download_verified,converted,final_path,'
                                     'exists_in_other_library,skip_download,external_library_source,external_library_rows')

    def test_progress_from_another_playlist_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1)], {'1': {'position': 1, 'source_id': 'outro_video', 'status': 'pending'}})
            batch = runner.Runner(root, [yt_track(1)], {'automatic_download_enabled': True}, api=object())
            with self.assertRaises(ValueError):
                batch.run(download=True)

    def test_excluded_tracks_are_never_searched_and_edit_request_ends_the_round(self):
        searched = []
        with tempfile.TemporaryDirectory() as temp:
            tracks = [yt_track(1, excluded=True), yt_track(2)]
            root = make(temp, tracks)
            batch = runner.Runner(root, tracks, {'automatic_download_enabled': True}, api=object(),
                                  matcher=lambda *_: [])
            batch.find_candidates = lambda track: searched.append(track['position']) or []
            result = batch.run(download=True)
            self.assertEqual(searched, [2])
            self.assertEqual(result['tracks']['1']['status'], 'skipped_by_user')
            self.assertEqual(batch.run(download=False)['tracks']['1']['status'], 'skipped_by_user')
            (root / runner.EDIT_REQUEST_FILE).write_text('{"pedidos": []}')
            self.assertTrue(batch.stop_requested())

    def test_duration_tolerance_comes_from_the_track(self):
        stream = {'codec_type': 'audio', 'codec_name': 'pcm_s16le', 'sample_rate': '44100', 'channels': 2,
                  'bits_per_raw_sample': '16', 'duration': '312'}

        def command(args, **kwargs):
            return type('R', (), {'stdout': json.dumps({'streams': [stream], 'format': {}})})()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'a.wav'
            path.write_bytes(b'x')
            validator = runner.AudioValidator(command=command)
            validator.validate(path, {'format': 'WAV', 'size': 1}, {'duration_ms': 300000, 'duration_tolerance_ms': 15000})
            with self.assertRaises(ValueError):
                validator.validate(path, {'format': 'WAV', 'size': 1}, {'duration_ms': 300000})
        self.assertEqual(matching.duration_tolerance_ms({'duration_tolerance_ms': 10 ** 9}), 60000)
        self.assertEqual(matching.duration_tolerance_ms({'duration_tolerance_ms': True}), 6000)


class MatchingReadingTests(unittest.TestCase):
    def responses(self, *filenames, length=300):
        return [{'username': 'peer', 'hasFreeUploadSlot': True, 'queueLength': 0, 'uploadSpeed': 1,
                 'files': [{'filename': name, 'size': 50_000_000, 'length': length, 'bitDepth': 16, 'sampleRate': 44100}
                           for name in filenames]}]

    def inverted_track(self):
        # O vídeo era "Ghostrack - Tiefschwarz": a leitura padrão pôs o título no lugar do artista.
        return yt_track(1, title='Tiefschwarz', artists=('Ghostrack',),
                        alternate_reading={'title': 'Ghostrack', 'artists': [{'name': 'Tiefschwarz'}],
                                           'artists_display': 'Tiefschwarz'})

    def test_inverted_title_is_found_by_the_alternate_reading(self):
        track = self.inverted_track()
        found = matching.candidates(track, self.responses(r'Music\Tiefschwarz\Tiefschwarz - Ghostrack.wav'))
        self.assertEqual([c.get('reading') for c in found], ['alternate'])
        named = runner.reading_track(track, found[0])
        self.assertEqual((named['artists_display'], named['title']), ('Tiefschwarz', 'Ghostrack'))
        self.assertEqual(matching.candidates(dict(track, alternate_reading=None),
                                             self.responses(r'Music\Tiefschwarz\Tiefschwarz - Ghostrack.wav')), [])

    def test_normal_reading_wins_and_other_rules_still_apply(self):
        track = yt_track(1, title='Ghostrack', artists=('Tiefschwarz',),
                         alternate_reading={'title': 'Tiefschwarz', 'artists': [{'name': 'Ghostrack'}]})
        found = matching.candidates(track, self.responses(r'Music\Tiefschwarz - Ghostrack.wav'))
        self.assertEqual([c.get('reading') for c in found], [None])
        self.assertEqual(runner.reading_track(track, found[0]), track)
        too_long = matching.candidates(self.inverted_track(),
                                       self.responses(r'Music\Tiefschwarz - Ghostrack.wav', length=340))
        self.assertEqual(too_long, [])  # duração fora da tolerância continua recusando


if __name__ == '__main__':
    unittest.main()


class RetryRequestTests(unittest.TestCase):
    def test_retry_request_ends_the_round_and_shows_as_pending(self):
        import painel_estado
        import retry_policy
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [yt_track(1), yt_track(2)], {
                '1': {'position': 1, 'source_id': 'vid00000001', 'status': 'notfound'},
                '2': {'position': 2, 'source_id': 'vid00000002', 'status': 'pending'}})
            batch = runner.Runner(root, [yt_track(1)], {})
            self.assertFalse(batch.stop_requested())
            retry_policy.request(root, 'todas')
            self.assertTrue(batch.stop_requested())
            state = painel_estado.playlist_state(root, 0)
            self.assertTrue(state['rebusca_pendente'])
            self.assertEqual([f['rebusca_pendente'] for f in state['faixas']], [True, False])
            retry_policy.apply(root)
            state = painel_estado.playlist_state(root, 0)
            self.assertFalse(state['rebusca_pendente'] or any(f['rebusca_pendente'] for f in state['faixas']))
