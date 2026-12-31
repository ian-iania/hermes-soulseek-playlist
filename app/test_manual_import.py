import json
import tempfile
import unittest
from pathlib import Path

import atualizar_lista
import edicoes
import manual_import
import painel_estado
import playlist_import
from runner import single_instance

TEXTO = '''Jimi Jules, Modern Tales - Whisper To Me (Original Mix)

MATTIC (BR), Meriva, D-Nox, Kamilo Sanclemente - Piece of Hope (D-Nox & Kamilo Sanclemente Remix) 7:02
'''


class ParseTests(unittest.TestCase):
    def test_line_formats(self):
        parse = manual_import.parse_line
        self.assertEqual(parse('A, B - Nome (Dub) 6:15'), (['A', 'B'], 'Nome (Dub)', 375000))
        self.assertEqual(parse('A – Nome | 6:15'), (['A'], 'Nome', 375000))
        self.assertEqual(parse('A - Nome (6:15)'), (['A'], 'Nome', 375000))
        self.assertEqual(parse('D-Nox - Nome - Outro Remix'), (['D-Nox'], 'Nome - Outro Remix', None))
        self.assertEqual(parse('John Cage - 4:33'), (['John Cage'], '4:33', None))

    def test_errors_name_the_line_and_repeats_are_dropped(self):
        with self.assertRaisesRegex(manual_import.ManualImportError, 'Linha 2'):
            manual_import.parse_tracks('A - B\nsem separador')
        with self.assertRaisesRegex(manual_import.ManualImportError, 'Linha 1: A duração'):
            manual_import.parse_tracks('A - B 0:05')
        for vazio in ('', ' \n ', None):
            with self.assertRaises(manual_import.ManualImportError):
                manual_import.parse_tracks(vazio)
        self.assertEqual(len(manual_import.parse_tracks('A - B\na  -  b\nA - C')), 2)
        with self.assertRaisesRegex(manual_import.ManualImportError, '100'):
            manual_import.parse_tracks('\n'.join(f'A - T{n}' for n in range(101)))


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / 'base'
        self.base.mkdir()
        self.destino = Path(temp.name) / 'DJ'

    def create(self, name='Jimi Jules Nova', text=TEXTO):
        return manual_import.create_project(self.base, name, text, self.destino)

    def catalog(self, root):
        return json.loads((root / 'playlist.json').read_text(encoding='utf-8'))

    def test_creates_the_playlist_with_downloads_off(self):
        result = self.create()
        root = self.base / 'Jimi Jules Nova'
        self.assertEqual((result['pasta'], result['fonte'], result['faixas'], result['revisao']),
                         ('Jimi Jules Nova', 'manual', 2, 1))
        criteria = json.loads((root / 'criterios_busca.json').read_text(encoding='utf-8'))
        self.assertIs(criteria['automatic_download_enabled'], False)
        self.assertIs(criteria['user_authorized_downloads'], False)
        state = painel_estado.playlist_state(root, 1)
        self.assertEqual((state['situacao'], state['fonte']), ('nao_iniciada', 'manual'))
        self.assertEqual([f['rotulo'] for f in state['faixas']][0], 'Revisar: sem duração')
        self.assertEqual(state['faixas'][1]['duracao'], '7:02')

    def test_bad_input_leaves_nothing_behind(self):
        for name, text in (('', TEXTO), ('X', 'errada'), ('n' * 81, TEXTO)):
            with self.assertRaises(playlist_import.ImportacaoError):
                self.create(name, text)
        self.assertEqual(list(self.base.iterdir()), [])
        self.create()
        with self.assertRaisesRegex(playlist_import.ImportacaoError, 'Já existe'):
            self.create()

    def test_missing_duration_is_filled_by_editing(self):
        self.create()
        root = self.base / 'Jimi Jules Nova'
        op = {'op': 'editar', 'position': 1, 'artists': ['Jimi Jules'], 'title': 'Whisper To Me', 'duration_ms': 375000}
        edicoes.check(root, op)
        edicoes.request(root, op)
        edicoes.apply(root)
        track = self.catalog(root)['tracks'][0]
        self.assertEqual((track['duration_ms'], track['version_requires_review']), (375000, False))

    def test_add_tracks(self):
        self.create()
        root = self.base / 'Jimi Jules Nova'
        result = manual_import.add_tracks(root, TEXTO + 'Novo - Faixa 5:00\nOutro - Sem Tempo')
        self.assertEqual(result, {'novas': 2, 'repetidas': 2, 'revisao': 1})
        tracks = self.catalog(root)['tracks']
        self.assertEqual([t['position'] for t in tracks], [1, 2, 3, 4])
        self.assertFalse(any(t.get('removed_from_source') for t in tracks))

    def test_excluded_track_can_be_typed_again(self):
        self.create()
        root = self.base / 'Jimi Jules Nova'
        edicoes.request(root, {'op': 'excluir', 'position': 2})
        edicoes.apply(root)
        for esperado in (1, 0):
            self.assertEqual(manual_import.add_tracks(root, TEXTO.splitlines()[2])['novas'], esperado)

    def test_add_refuses_other_sources_and_running_playlists(self):
        self.create()
        root = self.base / 'Jimi Jules Nova'
        with single_instance(root):
            with self.assertRaisesRegex(manual_import.ManualImportError, 'Pausar'):
                manual_import.add_tracks(root, 'A - B')
        catalog = dict(self.catalog(root), source='spotify')
        (root / 'playlist.json').write_text(json.dumps(catalog), encoding='utf-8')
        with self.assertRaisesRegex(manual_import.ManualImportError, 'cadastro manual'):
            manual_import.add_tracks(root, 'A - B')

    def test_update_list_explains_there_is_no_link(self):
        self.create()
        with self.assertRaisesRegex(ValueError, 'digitada'):
            atualizar_lista.update(self.base / 'Jimi Jules Nova')


if __name__ == '__main__':
    unittest.main()
