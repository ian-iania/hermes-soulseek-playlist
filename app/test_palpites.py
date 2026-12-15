"""Palpite dos catálogos para vídeos do YouTube em "Revisar" e edição com duração."""
import io
import json
import tempfile
import unittest
from pathlib import Path

import edicoes
import painel_estado
import palpites


class FakeOpener:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, request, timeout=None):
        self.calls.append(request.full_url)
        for fragment, body in self.routes.items():
            if fragment in request.full_url:
                if isinstance(body, Exception):
                    raise body
                return io.BytesIO(json.dumps(body).encode('utf-8'))
        raise OSError('sem rota: ' + request.full_url)


def video(position=1, title='Moodymann presents Nuttin But Magic', reason='sem_artista', seconds=540, **extra):
    value = {'position': position, 'source': 'youtube', 'source_id': f'v{position:010d}',
             'youtube_title': title, 'title': title, 'artists': [], 'artists_display': '',
             'duration_ms': seconds * 1000, 'duration_tolerance_ms': 15000,
             'version_requires_review': True, 'review_reason': reason}
    value.update(extra)
    return value


DEEZER_FREE = {'data': [
    {'title': 'Nuttin But Magic', 'duration': 541, 'artist': {'name': 'Moodymann'}},
    {'title': 'Black Mahogani', 'duration': 400, 'artist': {'name': 'Moodymann'}},       # outro título
    {'title': 'Nuttin But Magic (Live Edit)', 'duration': 540, 'artist': {'name': 'Moodymann'}},   # outra versão
    {'title': 'Magic', 'duration': 540, 'artist': {'name': 'Someone Else'}},             # artista fora do vídeo
]}
DISCOGS_SEARCH = {'results': [{'id': 7}]}
DISCOGS_RELEASE = {'artists': [{'name': 'Moodymann'}], 'tracklist': [
    {'type_': 'track', 'title': 'Nuttin But Magic', 'duration': '9:02'},
    {'type_': 'track', 'title': 'Shades Of Jae', 'duration': '7:00'}]}


class GuessTests(unittest.TestCase):
    def test_video_without_artist_gets_a_guess_that_fits_the_video_title(self):
        opener = FakeOpener({'api.deezer.com': DEEZER_FREE, 'database/search': DISCOGS_SEARCH,
                             'releases/7': DISCOGS_RELEASE})
        value, answered = palpites.guess(video(), config={'discogs_token': 't' * 30}, opener=opener)
        self.assertTrue(answered)
        self.assertEqual((value['artists'], value['title']), (['Moodymann'], 'Nuttin But Magic'))
        self.assertEqual(value['fontes'], ['Deezer', 'Discogs'])   # os dois catálogos concordam
        self.assertTrue(any('q=Moodymann+Nuttin+But+Magic' in url for url in opener.calls))
        self.assertFalse(any('musicbrainz' in url for url in opener.calls))

    def test_queries_drop_presents_and_feat_and_split_artist_from_title(self):
        self.assertEqual(palpites.video_queries('Moodymann presents nuttn but magic feat...J.A.N.'),
                         ('Moodymann nuttn but magic J.A.N.', ('Moodymann', 'nuttn but magic')))
        self.assertEqual(palpites.video_queries('got house?'), ('got house', None))
        self.assertEqual(palpites.video_queries('Intro'), (None, None))

    def test_one_version_among_several_is_not_guessed(self):
        versions = {'data': [
            {'title': 'The True Story Of House Music (Body Mechanix Authentic Garage Groove)', 'duration': 285,
             'artist': {'name': 'L.B. Bad'}},
            {'title': 'The True Story Of House Music (Body Mechanix Instrumental)', 'duration': 286,
             'artist': {'name': 'L.B. Bad'}}]}
        item = video(title='The Prince of Dance Music, L B Bad Presents The True Story of House Music', seconds=295)
        self.assertEqual(palpites.guess(item, config={}, opener=FakeOpener({'api.deezer.com': versions})), (None, True))

    def test_nothing_that_fits_gives_no_guess_but_counts_as_consulted(self):
        opener = FakeOpener({'api.deezer.com': {'data': [
            {'title': 'Magic', 'duration': 540, 'artist': {'name': 'Someone Else'}}]}})
        self.assertEqual(palpites.guess(video(), config={}, opener=opener), (None, True))

    def test_guess_must_match_the_video_duration(self):
        opener = FakeOpener({'api.deezer.com': {'data': [
            {'title': 'Nuttin But Magic', 'duration': 300, 'artist': {'name': 'Moodymann'}}]}})
        self.assertEqual(palpites.guess(video(), config={}, opener=opener)[0], None)

    def test_catalogs_offline_is_not_a_consultation(self):
        opener = FakeOpener({'api.deezer.com': OSError('fora do ar')})
        self.assertEqual(palpites.guess(video(), config={}, opener=opener), (None, False))

    def test_video_without_duration_takes_the_duration_from_the_catalogs(self):
        track = video(title='Wait A Minute', reason='sem_duracao', seconds=0,
                      artists=[{'name': 'Ilkay Yeler'}], artists_display='Ilkay Yeler')
        opener = FakeOpener({
            'api.deezer.com': {'data': [{'title': 'Wait A Minute', 'duration': 375, 'artist': {'name': 'Ilkay Yeler'}},
                                        {'title': 'Wait A Minute (Dub)', 'duration': 380, 'artist': {'name': 'Ilkay Yeler'}}]},
            'musicbrainz.org': {'recordings': [{'score': 100, 'title': 'Wait a Minute', 'length': 377000,
                                                'artist-credit': [{'name': 'Ilkay Yeler'}]}]}})
        value, _ = palpites.guess(track, config={}, opener=opener, sleep=lambda s: None)
        self.assertEqual(value['duration_ms'], 376000)   # mediana dos catálogos que concordam
        self.assertEqual(value['fontes'], ['Deezer', 'MusicBrainz'])
        # Sem duração no catálogo não há palpite: a duração é o motivo da revisão.
        opener = FakeOpener({'api.deezer.com': {'data': [{'title': 'Wait A Minute', 'duration': 0,
                                                          'artist': {'name': 'Ilkay Yeler'}}]},
                             'musicbrainz.org': {'recordings': []}})
        self.assertEqual(palpites.guess(track, config={}, opener=opener, sleep=lambda s: None), (None, True))


class UpdateTests(unittest.TestCase):
    def playlist(self, temp, tracks):
        root = Path(temp) / 'Yt'
        root.mkdir()
        (root / 'playlist.json').write_text(json.dumps({'source': 'youtube', 'tracks': tracks}))
        (root / 'criterios_busca.json').write_text('{}')
        return root

    def test_consults_a_few_per_cycle_once_each_and_retries_errors_later(self):
        tracks = [video(1), video(2, title='DJ Thing presents Other Song'), video(3, title='Third Upload Here'),
                  video(4, reason=None, version_requires_review=False), dict(video(5), source='spotify')]
        with tempfile.TemporaryDirectory() as temp:
            root = self.playlist(temp, tracks)
            opener = FakeOpener({'api.deezer.com': DEEZER_FREE})
            self.assertEqual(palpites.update(root, now=100, limit=2, config={}, opener=opener), 2)
            self.assertEqual(palpites.update(root, now=101, limit=2, config={}, opener=opener), 1)
            self.assertEqual(palpites.update(root, now=102, limit=2, config={}, opener=opener), 0)
            stored = palpites.load(root)
            self.assertEqual(sorted(stored), ['1', '2', '3'])
            self.assertEqual(stored['1']['palpite']['title'], 'Nuttin But Magic')
            self.assertIsNone(stored['2']['palpite'])
            offline = FakeOpener({'api.deezer.com': OSError('fora')})
            catalog = json.loads((root / 'playlist.json').read_text())
            catalog['tracks'][2]['title'] = 'Third Upload Renamed'   # título mudou: consulta de novo
            (root / 'playlist.json').write_text(json.dumps(catalog))
            self.assertEqual(palpites.update(root, now=200, config={}, opener=offline), 1)
            self.assertIn('erro_em', palpites.load(root)['3'])
            self.assertEqual(palpites.update(root, now=200 + 1800, config={}, opener=opener), 0)   # espera 1 h
            self.assertEqual(palpites.update(root, now=200 + 3700, config={}, opener=opener), 1)

    def test_spotify_playlists_are_left_alone(self):
        with tempfile.TemporaryDirectory() as temp:
            root = self.playlist(temp, [dict(video(1), source='spotify')])
            opener = FakeOpener({})
            self.assertEqual(palpites.update(root, now=1, config={}, opener=opener), 0)
            self.assertEqual(opener.calls, [])
            self.assertFalse((root / palpites.FILE).exists())

    def test_panel_shows_the_guess_only_while_the_track_is_in_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = self.playlist(temp, [video(1)])
            palpites.update(root, now=1, config={}, opener=FakeOpener({'api.deezer.com': DEEZER_FREE}))
            faixa = painel_estado.playlist_state(root, 0)['faixas'][0]
            self.assertEqual(faixa['palpite']['artists_display'], 'Moodymann')
            edicoes.request(root, {'op': 'editar', 'position': 1, 'artists': ['Moodymann'], 'title': 'Nuttin But Magic'})
            edicoes.apply(root, now=5)
            faixa = painel_estado.playlist_state(root, 0)['faixas'][0]
            self.assertIsNone(faixa['palpite'])
            self.assertNotEqual(faixa['grupo'], 'revisao')


class DurationEditTests(unittest.TestCase):
    def test_clean_duration(self):
        self.assertEqual(edicoes.clean_duration('6:15'), 375000)
        self.assertEqual(edicoes.clean_duration(375000), 375000)
        self.assertIsNone(edicoes.clean_duration(''))
        for bad in ('6:75', '615', 'abc', '0:10', '25:00', '1:02:03', True, 1.5):
            with self.assertRaises(ValueError):
                edicoes.clean_duration(bad)

    def test_video_without_duration_can_only_be_edited_with_one(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'Yt'
            root.mkdir()
            track = video(1, title='Wait A Minute', reason='sem_duracao', seconds=0,
                          artists=[{'name': 'Ilkay Yeler'}], artists_display='Ilkay Yeler')
            (root / 'playlist.json').write_text(json.dumps({'source': 'youtube', 'tracks': [track]}))
            op = {'op': 'editar', 'position': 1, 'artists': ['Ilkay Yeler'], 'title': 'Wait A Minute'}
            with self.assertRaises(ValueError) as error:
                edicoes.check(root, op)
            self.assertIn('duração', str(error.exception))
            edicoes.request(root, op)
            self.assertEqual(edicoes.apply(root, now=1)['recusados'][0]['motivo'], edicoes.NEEDS_DURATION)
            edicoes.request(root, dict(op, duration_ms=375000, palpite={'fontes': ['Deezer']}, duration_from='catalogo'))
            self.assertEqual(len(edicoes.apply(root, now=2)['aplicados']), 1)
            saved = json.loads((root / 'playlist.json').read_text())['tracks'][0]
            self.assertEqual((saved['duration_ms'], saved['duration_display']), (375000, '6:15'))
            self.assertEqual(saved['duration_from'], 'catalogo')
            self.assertFalse(saved['version_requires_review'])
            self.assertEqual(saved['accepted_guess']['fontes'], ['Deezer'])

    def test_duration_never_replaces_the_one_from_the_video(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'Yt'
            root.mkdir()
            (root / 'playlist.json').write_text(json.dumps({'source': 'youtube', 'tracks': [video(1)]}))
            edicoes.request(root, {'op': 'editar', 'position': 1, 'artists': ['A'], 'title': 'B', 'duration_ms': 100000})
            edicoes.apply(root, now=1)
            self.assertEqual(json.loads((root / 'playlist.json').read_text())['tracks'][0]['duration_ms'], 540000)


if __name__ == '__main__':
    unittest.main()
