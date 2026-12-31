"""Troca da edição curta pela completa e "Recarregar", com o Runner de verdade e API falsa."""
import json
import tempfile
import unittest
from pathlib import Path

import atualizar_lista
import biblioteca_local
import edicoes
import painel_estado
import recarregar
import versao_completa as vc
from runner import Runner

NOW = 1_800_000_000.0
HERE = Path(__file__).resolve().parent
LONG = {'status': 'completa', 'segundos': 461, 'confianca': 'alta', 'fontes': ['Apple', 'Deezer'],
        'titulo': 'Song 1 (Extended Mix)', 'link': 'https://x', 'titulos': ['Song 1 (Extended Mix)'],
        'titulos_catalogo': ['Song 1 (Extended Mix)']}
CRITERIA = {'automatic_download_enabled': True, 'user_authorized_downloads': True, 'format_preference': ['FLAC', 'MP3_CBR_320'],
            'search_query_strategy': 'broad_artist_core', 'buscas_extras': True, 'nomes_alternativos': True,
            'trocar_fila_parada_minutos': 30,
            'delivery': {'output_format': 'mp3_320', 'portable_copy_profile': {}}}


def track(n, seconds=176, **extra):
    return dict({'position': n, 'spotify_id': f'id{n}', 'title': f'Song {n}', 'artists': [{'name': 'Artist'}],
                 'artists_display': 'Artist', 'duration_ms': seconds * 1000, 'duration_display': '2:56'}, **extra)


class Validator:
    """Confere pela duração escrita no arquivo e entrega um MP3 com o título da faixa."""

    def validate(self, path, candidate, t):
        if abs(int(Path(path).read_text()) * 1000 - t['duration_ms']) > 6000:
            raise ValueError('Duração não corresponde à versão exata')
        return {'format': candidate['format']}

    def deliver(self, source, candidate, t, output_dir, profile, existing=None, delivery=None):
        self.validate(source, candidate, t)
        if existing:
            return dict(existing)
        target = Path(output_dir) / f"{t['position']:03d} - {t['title']}.mp3"
        copy = Path(output_dir) / 'Sem perda' / f"{t['position']:03d} - {t['title']}.flac"
        copy.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise ValueError('Arquivo final existente sem proveniência verificada')
        target.write_text(Path(source).read_text())
        if not copy.exists():
            copy.write_text(Path(source).read_text())
        return {'source_path': str(source), 'final_path': str(target), 'lossless_copy': {'path': str(copy), 'format': 'FLAC'}}


class Api:
    """A rede tem a curta e a completa de cada faixa, com o MESMO nome de arquivo de download."""

    def __init__(self, base, lengths=(176, 461)):
        self.base, self.lengths, self.searches, self.queued, self.batches, self.cancelled = Path(base), lengths, [], [], {}, []

    def search(self, query, prefix, **_):
        self.searches.append(query)
        n = query.split()[2]
        files = [{'filename': f'Artist\\{s}\\{"Song " + n + (" (Extended Mix)" if s > 420 else "")}.flac', 'size': 1000 + s,
                  'length': s} for s in self.lengths]
        return {'id': 's', 'state': {'id': 's', 'isComplete': True}, 'responses': [{'username': 'u', 'files': files}]}

    def enqueue(self, candidate, search_id, t, batch_id=None):
        self.queued.append((t['position'], candidate['length']))
        folder = self.base / 'Downloads' / 'Lista' / f"{t['position']:03d}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / candidate['filename'].split('\\')[-1]).write_text(str(candidate['length']))
        self.batches[batch_id] = {'transfers': [{'filename': candidate['filename'], 'id': 't', 'bytesTransferred': 1,
                                                 'state': 'Completed, Succeeded'}]}
        return self.batches[batch_id]

    def batch(self, batch_id):
        return self.batches[batch_id]

    def cancel(self, user, transfer):
        self.cancelled.append(transfer)


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve() / 'app'
        self.root, self.out = self.base / 'Lista', self.base.parent / 'Prontas' / 'Lista'
        self.root.mkdir(parents=True)
        self.out.mkdir(parents=True)
        self.api, self.trash = Api(self.base), []
        self.write(track(1), track(2))

    def write(self, *tracks):
        (self.root / 'playlist.json').write_text(json.dumps({
            'playlist_id': 'P', 'playlist_name': 'Lista', 'source': 'spotify', 'tracks': list(tracks)}))
        (self.root / 'criterios_busca.json').write_text(json.dumps(dict(CRITERIA, output_dir=str(self.out))))

    def tracks(self):
        return json.loads((self.root / 'playlist.json').read_text())['tracks']

    def record(self, n=1):
        return json.loads((self.root / 'progresso.json').read_text())['tracks'][str(n)]

    def download(self):
        return Runner(self.root, self.tracks(), dict(CRITERIA, output_dir=str(self.out)), api=self.api, validator=Validator(),
                      clock=lambda: NOW, sleep=lambda s: None, alternatives=lambda t: []).run(download=True)

    def find(self, t):
        return dict(LONG) if t['title'] == 'Song 1' else {'status': 'sem_versao_longa', 'erros': []}

    def identify(self, find=None):
        vc.start(self.root, NOW)
        while vc.step(self.root, NOW, find or self.find):
            pass

    def throw(self, path):
        self.trash.append(Path(path).name)
        Path(path).unlink()

    def finish(self):
        return vc.finish(self.root, NOW, trash=self.throw)

    def names(self):
        return sorted(p.name for p in self.out.rglob('*') if p.is_file())


class SwapTests(Base):
    def test_short_leaves_only_after_the_long_one_arrives(self):
        self.download()
        self.assertEqual(self.api.queued, [(1, 176), (2, 176)])
        self.identify()
        edicoes.apply(self.root, now=NOW)
        self.assertEqual(self.finish(), [])
        self.assertIn('001 - Song 1.mp3', self.names())                     # a curta continua no disco
        self.assertEqual((self.record()['status'], self.record(2)['status']), ('pending', 'completed_verified'))
        self.download()
        self.assertEqual(self.api.queued[2:], [(1, 461)])                   # só a trocada foi buscada
        self.assertEqual(len(self.finish()), 1)
        self.assertEqual(sorted(self.trash), ['001 - Song 1.flac', '001 - Song 1.mp3', 'Song 1.flac'])
        self.assertEqual(self.names(), ['001 - Song 1 (Extended Mix).flac', '001 - Song 1 (Extended Mix).mp3',
                                        '002 - Song 2.flac', '002 - Song 2.mp3'])
        self.assertEqual(self.finish(), [])
        self.download()                                                     # rodada seguinte: nada muda
        self.assertEqual(self.record()['status'], 'completed_verified')

    def test_long_version_not_found_keeps_the_short_and_can_be_undone(self):
        self.download()
        self.identify()
        edicoes.apply(self.root, now=NOW)
        self.api.lengths = (176,)
        self.download()
        self.assertEqual((self.record()['status'], self.finish(), self.trash), ('notfound', [], []))
        edicoes.request(self.root, {'op': 'ficar_com_curta', 'position': 1})
        edicoes.apply(self.root, now=NOW)
        t, r = self.tracks()[0], self.record()
        self.assertEqual((t['title'], t['duration_ms'], r['status']), ('Song 1', 176000, 'completed_verified'))
        self.assertNotIn('edicao_curta', r)
        queued = len(self.api.queued)
        self.download()                                                     # o runner reconfere e aceita a curta
        self.assertEqual((self.record()['status'], len(self.api.queued)), ('completed_verified', queued))
        self.identify()                                                     # a escolha vale nas próximas conferências
        self.assertEqual(edicoes.pending_positions(self.root), set())

    def test_medium_confidence_waits_for_the_click_and_low_is_ignored(self):
        self.download()
        self.identify(lambda t: dict(LONG, confianca='media' if t['title'] == 'Song 1' else 'baixa'))
        self.assertEqual(edicoes.pending_positions(self.root), set())
        rows = {f['posicao']: f for f in painel_estado.playlist_state(self.root, NOW)['faixas']}
        self.assertEqual(rows[1]['versao_oferta']['duracao'], '7:41')
        self.assertIsNone(rows[2]['versao_oferta'])
        with self.assertRaises(ValueError):
            vc.op_from_offer(self.root, 2)
        edicoes.request(self.root, vc.op_from_offer(self.root, 1))
        self.assertEqual(edicoes.apply(self.root, now=NOW)['recusados'], [])
        self.assertEqual(self.tracks()[0]['title'], 'Song 1 (Extended Mix)')

    def test_catalog_offline_is_tried_again_later(self):
        self.identify(lambda t: {'status': 'sem_resposta', 'erros': ['x']})
        self.assertFalse(vc.step(self.root, NOW + 60, self.find))
        while vc.step(self.root, NOW + 1000, self.find):
            pass
        self.assertEqual(edicoes.pending_positions(self.root), {1})

    def test_user_file_outside_the_app_is_never_trashed(self):
        self.download()
        mine = self.base.parent / 'Minha' / 'Song 1.mp3'
        mine.parent.mkdir()
        mine.write_text('176')
        progress = json.loads((self.root / 'progresso.json').read_text())
        progress['tracks']['1']['final_path'] = str(mine)
        (self.root / 'progresso.json').write_text(json.dumps(progress))
        self.identify()
        edicoes.apply(self.root, now=NOW)
        self.download()
        self.finish()
        self.assertTrue(mine.is_file())

    def test_trash_failure_keeps_the_file_and_reports(self):
        self.download()
        self.identify()
        edicoes.apply(self.root, now=NOW)
        self.download()

        def broken(path):
            raise OSError('sem permissão')
        self.assertEqual(vc.finish(self.root, NOW, trash=broken)[0]['erro'], 'sem permissão')
        self.assertIn('001 - Song 1.mp3', self.names())
        self.assertEqual(self.finish(), [])                                 # não insiste a cada ciclo
        self.assertEqual(len(vc.finish(self.root, NOW + 4000, trash=self.throw)), 1)

    def test_long_version_already_on_the_computer_is_not_downloaded(self):
        library = self.base.parent / 'Musica' / 'Artist'
        library.mkdir(parents=True)
        (library / 'Artist - Song 1 (Original Mix).flac').write_text('461')
        self.identify()
        edicoes.apply(self.root, now=NOW)
        result = biblioteca_local.check(self.root, base=self.base, validator=Validator(), now=NOW, positions=[1],
                                        folders=[library.parent], config_path=self.base / 'x.json')
        self.assertEqual(result['ja_tenho'], 1)

    def test_old_code_copy_is_refused(self):
        (self.root / 'app').mkdir()
        (self.root / 'app' / 'matching.py').write_text('# antigo')
        self.identify()
        self.assertEqual(edicoes.pending_positions(self.root), set())


class ReloadTests(Base):
    def fetch(self, tracks):
        fresh = {'playlist_id': 'P', 'source': 'spotify', 'tracks': tracks, 'expected_count_from_public_playlist': len(tracks)}
        return lambda source, link, opener=None: (fresh, {})

    def reload(self, tracks, **kw):
        return recarregar.run(self.root, HERE, fetch=self.fetch(tracks), now=NOW, **kw)

    def test_existing_stay_deleted_and_excluded_come_back(self):
        self.write(*(track(n, 400) for n in range(1, 5)))
        self.api.lengths = (400,)
        self.download()
        Path(self.record(2)['final_path']).unlink()                         # apagada do disco
        edicoes.request(self.root, {'op': 'excluir', 'position': 3})        # excluída, arquivo no disco
        edicoes.request(self.root, {'op': 'excluir', 'position': 4})        # excluída e apagada
        edicoes.apply(self.root, now=NOW)
        Path(self.record(4)['final_path']).unlink()
        self.assertEqual((len(recarregar.preview(self.root)['excluidas']), len(recarregar.preview(self.root)['apagadas'])), (2, 1))
        result = self.reload([track(n, 400) for n in range(1, 6)])
        self.assertEqual((result['novas'], result['excluidas_de_volta'], result['apagadas_de_volta']), (1, 2, 2))
        self.assertTrue(result['codigo_atualizado'])
        self.assertTrue(vc.supported(self.root))
        before = len(self.api.queued)
        self.download()
        self.assertEqual([p for p, _ in self.api.queued[before:]], [2, 4, 5])
        self.assertEqual({self.record(n)['status'] for n in range(1, 6)}, {'completed_verified'})
        self.assertFalse(self.reload([track(n, 400) for n in range(1, 6)])['codigo_atualizado'])

    def test_update_list_still_keeps_excluded_out(self):
        edicoes.request(self.root, {'op': 'excluir', 'position': 1})
        edicoes.apply(self.root, now=NOW)
        atualizar_lista.update(self.root, now=NOW, fetch=self.fetch([track(1), track(2)]))
        self.assertTrue(self.tracks()[0]['excluded'])
        self.assertEqual(self.reload([track(1), track(2)], restore_excluded=False)['excluidas_de_volta'], 0)

    def test_unreachable_folder_is_not_deleted_music(self):
        self.download()
        self.out.rename(self.out.with_name('Fora'))
        self.assertEqual(recarregar.missing_files(self.root), [])

    def test_reload_keeps_the_long_version(self):
        self.identify()
        edicoes.apply(self.root, now=NOW)
        self.reload([track(1), track(2)])
        self.assertEqual(self.tracks()[0]['duration_ms'], 461000)


if __name__ == '__main__':
    unittest.main()
