import json
import os
import tempfile
import unittest
from pathlib import Path

import eventos
import retry_policy

T = 1_790_000_000.0
C = {'username': 'ana', 'filename': 'a.mp3', 'format': 'MP3', 'size': 9}


class EventosTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'P'
        self.root.mkdir()
        self.catalog = {'extracted_at': '2026-09-20T10:00:00-03:00', 'tracks': [
            {'position': 1, 'spotify_id': 'x', 'title': 'Faixa', 'artists_display': 'Artista'}]}
        self.step = 0
        self.write('playlist.json', self.catalog)

    def write(self, name, value):
        self.step += 1
        path = self.root / name
        path.write_text(json.dumps(value), encoding='utf-8')
        os.utime(path, (self.step, self.step))   # mtime diferente a cada gravação

    def see(self, now, **record):
        self.write('progresso.json', {'tracks': {'1': dict({'position': 1}, **record)}})
        return [e['evento'] for e in eventos.observe(self.root, now)]

    def search(self, start, end, tag='attempt1'):
        folder = self.root / 'buscas'
        folder.mkdir(exist_ok=True)
        for suffix, value, when in (('request', {'searchText': 'artista faixa'}, start),
                                    ('state', {'isComplete': True, 'responseCount': 7}, end)):
            path = folder / f'001-{tag}-{suffix}.json'
            path.write_text(json.dumps(value))
            os.utime(path, (when, when))

    def test_ciclo_completo_na_ordem(self):
        self.see(T, status='pending')
        self.search(T + 1, T + 16)
        self.assertEqual(self.see(T + 17, status='queued', candidates=[C], candidate=C,
                                  attempts=[{'batch_id': 'b1', 'candidate': C}]), ['busca', 'achada', 'download_pedido'])
        self.assertEqual(self.see(T + 20, status='downloading', candidates=[C], candidate=C, bytes_transferred=4,
                                  attempts=[{'batch_id': 'b1', 'candidate': C}]), ['download_comecou'])
        self.assertEqual(self.see(T + 32, status='completed_verified', candidates=[C], candidate=C, bytes_transferred=9,
                                  verified_at=T + 30, attempts=[{'batch_id': 'b1', 'candidate': C}]), ['baixada'])
        log = eventos.read(self.root)
        busca = next(e for e in log if e['evento'] == 'busca')
        self.assertEqual((busca['ts'], busca['duracao_s'], busca['respostas'], busca['texto']), (T + 1, 15, 7, 'artista faixa'))
        self.assertEqual((log[-1]['ts'], log[-1]['origem'], log[-1]['usuario']), (T + 30, 'exato', 'ana'))

    def test_falha_nova_tentativa_e_desistencia(self):
        one = [{'batch_id': 'b1', 'candidate': C}]
        self.see(T, status='queued', candidates=[C], attempts=one)
        self.assertEqual(self.see(T + 5, status='transfer_failed', candidates=[C], attempts=one,
                                  errors=[{'phase': 'transfer_failed', 'reason': 'Completed, Errored'}],
                                  next_retry_at=T + 1805), ['download_falhou', 'nova_busca_agendada'])
        record = {'position': 1, 'status': 'transfer_failed', 'attempts': one, 'errors': [{}], 'candidates': [C]}
        retry_policy.reset(record, self.root, T + 1805, 'automatica')   # o registro real de uma volta
        self.assertEqual(self.see(T + 1806, **record), ['voltou_para_busca'])
        self.assertEqual(self.see(T + 1900, **dict(record, status='notfound', retry_exhausted=True)), ['nao_achada', 'desistiu'])

    def test_troca_de_usuario_registra_os_dois_pedidos(self):
        self.see(T, status='pending')
        bia = dict(C, username='bia')
        self.assertEqual(self.see(T + 1, status='downloading', candidates=[C, bia], candidate=bia, bytes_transferred=1,
                                  attempts=[{'batch_id': 'b1', 'candidate': C}, {'batch_id': 'b2', 'candidate': bia}],
                                  errors=[{'phase': 'fila_parada', 'reason': 'ana parada'}]),
                         ['achada', 'download_pedido', 'download_pedido', 'download_comecou', 'trocou_de_usuario'])

    def test_falha_diz_de_qual_usuario_e_download_rapido_fica_em_ordem(self):
        self.see(T, status='pending')
        bia = dict(C, username='bia')
        self.assertEqual(self.see(T + 9, status='completed_verified', verified_at=T + 8, candidates=[C, bia], candidate=bia,
                                  bytes_transferred=9, errors=[{'phase': 'transfer_failed', 'reason': 'Completed, Rejected'}],
                                  attempts=[{'batch_id': 'b1', 'candidate': C}, {'batch_id': 'b2', 'candidate': bia}])[-1], 'baixada')
        falha = next(e for e in eventos.read(self.root) if e['evento'] == 'download_falhou')
        self.assertEqual((falha['usuario'], falha['ts']), ('ana', T + 8))

    def test_sem_mudanca_nao_repete_nem_depois_de_reiniciar(self):
        self.see(T, status='notfound', next_retry_at=T + 60)
        size = (self.root / eventos.LOG_FILE).stat().st_size
        eventos._seen.clear()   # painel reiniciado
        self.assertEqual(eventos.observe(self.root, T + 9), [])
        self.assertEqual((self.root / eventos.LOG_FILE).stat().st_size, size)

    def test_playlist_antiga_ganha_o_passado_marcado(self):
        self.search(T - 500, T - 490)
        self.see(T, status='completed_verified', verified_at=T - 100, candidate=C,
                 retry_history=[{'at': T - 300, 'reason': 'automatica', 'status': 'notfound', 'attempts': 0}])
        log = eventos.read(self.root)
        self.assertEqual({e['origem'] for e in log}, {'reconstruido'})
        self.assertEqual(sorted(e['evento'] for e in log), ['baixada', 'busca', 'playlist_importada', 'voltou_para_busca'])

    def test_importada_pelo_painel_nao_duplica(self):
        eventos.imported(self.root, T)
        eventos.imported(self.root, T + 1)
        self.assertEqual([e['evento'] for e in eventos.read(self.root)], ['playlist_importada'])

    def test_worker_que_viu_primeiro_nao_duplica_a_importacao(self):
        eventos.observe(self.root, T)
        eventos.imported(self.root, T + 1)
        self.assertEqual([e['evento'] for e in eventos.read(self.root)], ['playlist_importada'])

    def test_exclusao_e_registrada_uma_vez(self):
        self.see(T, status='pending')
        self.catalog['tracks'][0].update(excluded=True, excluded_at=T + 3)
        self.write('playlist.json', self.catalog)
        self.assertEqual(self.see(T + 4, status='skipped_by_user'), ['excluida'])
        self.assertEqual(self.see(T + 5, status='skipped_by_user'), [])

    def test_linha_cortada_nao_estraga_o_log(self):
        path = self.root / eventos.LOG_FILE
        path.write_text('{"ts": 1, "eve')
        eventos.record(self.root, 'pausada', T)
        self.assertEqual([e['evento'] for e in eventos.read(self.root)], ['pausada'])

    def test_csv_em_portugues_e_sem_formula(self):
        eventos.record(self.root, 'busca', T, titulo='=HYPERLINK("x")', duracao_s=1.5)
        text = eventos.to_csv(self.root).decode('utf-8-sig')
        self.assertIn(';"\'=HYPERLINK(""x"")";', text)
        self.assertIn(';1,5;', text)


if __name__ == '__main__':
    unittest.main()
