"""Atualizar a lista de uma playlist já importada."""
import json
import tempfile
import unittest
from pathlib import Path

import atualizar_lista
import edicoes
import palpites
import painel_estado
import playlist_import
from runner import single_instance


def sp(position, title=None):
    return {'position': position, 'spotify_id': f'sp{position}', 'title': title or f'Faixa {position}',
            'artists_display': 'Artista', 'artists': [{'name': 'Artista'}], 'duration_ms': 200000}


def yt(position, source_id=None):
    return {'position': position, 'source': 'youtube', 'source_id': source_id or f'yt{position}',
            'title': f'Video {position}', 'artists_display': 'A', 'artists': [{'name': 'A'}], 'duration_ms': 200000}


def catalog(tracks, source='spotify', pid='PL1', total=None, truncated=False):
    return {'source': source, 'playlist_id': pid, 'playlist_name': 'Lista', 'tracks': tracks,
            'expected_count_from_public_playlist': len(tracks) if total is None else total,
            'truncated_by_embed_limit': truncated}


class FakeApi:
    def __init__(self):
        self.cancelled = []

    def cancel(self, user, transfer_id):
        self.cancelled.append((user, transfer_id))


def make(temp, tracks, records, **extra):
    root = Path(temp) / 'Lista'
    root.mkdir()
    data = catalog(tracks, **extra)
    (root / 'playlist.json').write_text(json.dumps(data))
    (root / 'progresso.json').write_text(json.dumps({'total': len(tracks), 'tracks': {
        str(r['position']): r for r in records}}))
    return root


def rec(position, status, **extra):
    return dict({'position': position, 'spotify_id': f'sp{position}', 'status': status}, **extra)


def run(root, fresh, **kw):
    return atualizar_lista.update(root, now=1000.0, fetch=lambda source, link, opener=None, now=None: (fresh, {'raw.json': {'x': 1}}), **kw)


def load(root, name='playlist.json'):
    return json.loads((Path(root) / name).read_text())


class PlanTests(unittest.TestCase):
    def test_new_tracks_are_added_with_new_positions_and_ready_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2)], [rec(1, 'completed_verified'), rec(2, 'notfound')])
            result = run(root, catalog([sp(1), sp(2), sp(9)]))
            self.assertEqual((result['novas'], result['sairam'], result['voltaram']), (1, 0, 0))
            cat = load(root)
            self.assertEqual([t['position'] for t in cat['tracks']], [1, 2, 3])
            self.assertEqual(cat['tracks'][2]['spotify_id'], 'sp9')
            self.assertTrue(cat['tracks'][2]['added_by_list_update_at'])
            progress = load(root, 'progresso.json')
            self.assertEqual(progress['tracks']['1']['status'], 'completed_verified')
            self.assertEqual(progress['total'], 3)
            self.assertTrue(list((root / 'backups').glob('lista-*/playlist.json')))
            self.assertTrue(list((root / 'originais').glob('raw-*.json')))

    def test_nothing_changed_makes_no_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1)], [rec(1, 'pending')])
            result = run(root, catalog([sp(1)]))
            self.assertEqual((result['novas'], result['sairam'], result['backup']), (0, 0, None))
            self.assertEqual(load(root)['last_list_check_at'], 1000.0)
            self.assertFalse((root / 'backups').exists())

    def test_removed_track_stops_being_searched_but_ready_file_stays(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2), sp(3)], [rec(1, 'completed_verified'), rec(2, 'notfound'), rec(3, 'pending')])
            result = run(root, catalog([sp(4)]))
            self.assertEqual((result['novas'], result['sairam']), (1, 3))
            progress = load(root, 'progresso.json')['tracks']
            self.assertEqual(progress['1']['status'], 'completed_verified')     # pronta: intocada
            self.assertTrue(progress['1']['removed_from_source'])
            for key in ('2', '3'):
                self.assertEqual(progress[key]['status'], 'skipped_by_user')
                self.assertTrue(progress[key]['skip_download'])

    def test_truncated_or_unknown_total_never_removes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2)], [rec(1, 'pending'), rec(2, 'pending')])
            result = run(root, catalog([sp(1), sp(5)], total=121, truncated=True))
            self.assertEqual((result['novas'], result['sairam'], result['lista_completa']), (1, 0, False))
            fresh = catalog([sp(1)])
            fresh['expected_count_from_public_playlist'] = None
            self.assertEqual(run(root, fresh)['sairam'], 0)
            self.assertNotIn('removed_from_source', load(root)['tracks'][1])

    def test_old_code_playlist_gets_new_tracks_but_removals_wait(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2)], [rec(1, 'pending'), rec(2, 'pending')])
            (root / 'app').mkdir()
            (root / 'app' / 'runner.py').write_text('# runner antigo, sem o campo novo')
            result = run(root, catalog([sp(1), sp(8)]))
            self.assertEqual((result['novas'], result['sairam'], result['saidas_adiadas']), (1, 0, 1))
            self.assertNotIn('removed_from_source', load(root)['tracks'][1])
            self.assertEqual(load(root, 'progresso.json')['tracks']['2']['status'], 'pending')
            (root / 'app' / 'runner.py').write_text("# novo: removed_from_source")
            result = run(root, catalog([sp(1), sp(8)]))
            self.assertEqual((result['novas'], result['sairam']), (0, 1))

    def test_returned_track_goes_back_to_search(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2)], [rec(1, 'pending'), rec(2, 'notfound')])
            run(root, catalog([sp(1)]))
            self.assertEqual(load(root, 'progresso.json')['tracks']['2']['status'], 'skipped_by_user')
            result = run(root, catalog([sp(1), sp(2)]))
            self.assertEqual((result['voltaram'], result['novas']), (1, 0))
            self.assertEqual(load(root, 'progresso.json')['tracks']['2']['status'], 'pending')
            self.assertNotIn('removed_from_source', load(root)['tracks'][1])

    def test_excluded_track_stays_excluded_even_if_in_source(self):
        with tempfile.TemporaryDirectory() as temp:
            tracks = [sp(1), dict(sp(2), excluded=True)]
            root = make(temp, tracks, [rec(1, 'pending'), rec(2, 'skipped_by_user')])
            result = run(root, catalog([sp(1), sp(2)]))
            self.assertEqual((result['novas'], result['voltaram'], result['sairam']), (0, 0, 0))
            result = run(root, catalog([sp(1)]))
            self.assertEqual(result['sairam'], 0)

    def test_active_transfer_of_removed_track_is_cancelled(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2)], [rec(1, 'pending'), rec(2, 'downloading', batch_id='b', transfer_id='t9',
                                                                    candidate={'username': 'fulano'})])
            api = FakeApi()
            run(root, catalog([sp(1)]), api=api)
            self.assertEqual(api.cancelled, [('fulano', 't9')])
            self.assertEqual(load(root, 'progresso.json')['tracks']['2']['status'], 'skipped_by_user')

    def test_youtube_uses_source_id(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'Yt'
            root.mkdir()
            (root / 'playlist.json').write_text(json.dumps(catalog([yt(1), yt(2)], source='youtube', pid='PLy')))
            (root / 'progresso.json').write_text(json.dumps({'tracks': {
                '1': {'position': 1, 'source_id': 'yt1', 'status': 'completed_verified'},
                '2': {'position': 2, 'source_id': 'yt2', 'status': 'pending'}}}))
            result = run(root, catalog([yt(1), yt(7)], source='youtube', pid='PLy'))
            self.assertEqual((result['novas'], result['sairam']), (1, 1))
            self.assertEqual(load(root)['tracks'][2]['source_id'], 'yt7')

    def test_refusals_change_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1)], [rec(1, 'pending')])
            before = (root / 'playlist.json').read_text()
            with self.assertRaisesRegex(ValueError, 'não corresponde'):
                run(root, catalog([sp(1)], pid='OUTRA'))
            with self.assertRaisesRegex(ValueError, 'não corresponde'):
                run(root, catalog([sp(1)], source='youtube'))
            lock = single_instance(root)
            lock.__enter__()
            try:
                with self.assertRaisesRegex(ValueError, 'Pausar'):
                    run(root, catalog([sp(1), sp(2)]))
            finally:
                lock.__exit__(None, None, None)
            self.assertEqual((root / 'playlist.json').read_text(), before)
            self.assertFalse((root / 'backups').exists())

    def test_source_error_is_friendly(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1)], [rec(1, 'pending')])

            def broken(source, link, opener=None, now=None):
                raise playlist_import.ImportacaoError('A playlist está privada.')
            with self.assertRaisesRegex(ValueError, 'privada'):
                atualizar_lista.update(root, fetch=broken)

    def test_old_playlist_without_source_field_is_spotify(self):
        self.assertEqual(atualizar_lista.source_of({'playlist_id': 'X'}), 'spotify')
        self.assertIn('open.spotify.com/playlist/X', atualizar_lista.link_of({'playlist_id': 'X'}))


class EffectsTests(unittest.TestCase):
    def test_removed_track_cannot_be_edited_and_has_no_guess(self):
        track = dict(yt(1), removed_from_source=True, review_reason='sem_artista', version_requires_review=True)
        self.assertIn('saiu da playlist', edicoes.edit_blocker(track, {'status': 'skipped_by_user'}))
        self.assertFalse(palpites.eligible(track))

    def test_panel_labels_removed_and_new(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make(temp, [sp(1), sp(2)], [rec(1, 'completed_verified'), rec(2, 'pending')])
            run(root, catalog([sp(1), sp(5)]))
            state = painel_estado.playlist_state(root, 2000.0)
            faixas = {f['posicao']: f for f in state['faixas']}
            self.assertTrue(faixas[2]['saiu_da_playlist'])
            self.assertEqual(faixas[2]['rotulo'], 'Saiu da playlist')
            self.assertTrue(faixas[3]['nova_na_lista'])
            self.assertTrue(faixas[1]['saiu_da_playlist'] is False)
            self.assertEqual(state['lista_verificada_em'], 1000.0)
            self.assertEqual(state['ultima_atualizacao_lista']['novas'], 1)


class FindExistingTests(unittest.TestCase):
    def test_finds_same_source_and_id_only(self):
        with tempfile.TemporaryDirectory() as temp:
            for name, data in (('A', catalog([], source='spotify', pid='37i9dQZF1DXcBWIGoYBM5M')),
                               ('B', catalog([], source='youtube', pid='PLHsZ25_k2u49YTvlcOLtY6Ow2ZvzUU3gB'))):
                (Path(temp) / name).mkdir()
                (Path(temp) / name / 'playlist.json').write_text(json.dumps(data))
            (Path(temp) / 'C').mkdir()
            self.assertEqual(playlist_import.find_existing(temp, 'https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=1'), 'A')
            self.assertEqual(playlist_import.find_existing(temp, 'https://www.youtube.com/playlist?list=PLHsZ25_k2u49YTvlcOLtY6Ow2ZvzUU3gB'), 'B')
            self.assertIsNone(playlist_import.find_existing(temp, 'https://open.spotify.com/playlist/OUTRAOUTRAOUTRA1234'))
            self.assertIsNone(playlist_import.find_existing(temp, 'lixo'))


if __name__ == '__main__':
    unittest.main()
