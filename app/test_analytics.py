import json
import tempfile
import unittest
from pathlib import Path

import analytics
import eventos

T = 1_790_000_000.0
DAY = 86400


def ev(name, ts, **data):
    return eventos._event(name, ts, data.pop('origem', 'observado'), posicao=data.pop('posicao', 1), **data)


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def playlist(self, name, records, events=(), **catalog):
        root = self.base / name
        root.mkdir()
        tracks = [{'position': i, 'spotify_id': str(i), 'title': 't'} for i in range(1, len(records) + 1)]
        (root / 'playlist.json').write_text(json.dumps(dict({'extracted_at': T, 'tracks': tracks}, **catalog)))
        (root / 'progresso.json').write_text(json.dumps({'tracks': {str(i): r for i, r in enumerate(records, 1)}}))
        eventos._append(root / eventos.LOG_FILE, list(events))
        return root

    @staticmethod
    def done(user, ts, **extra):
        return dict({'status': 'completed_verified', 'verified_at': ts,
                     'candidate': {'username': user, 'size': 10_000_000, 'format': 'mp3'}}, **extra)

    def test_totais_tempos_e_ranking_sem_log(self):
        a = self.playlist('A', [self.done('ana', T + 100), self.done('ana', T + 300, retry_count=2), {'status': 'notfound'},
                                {'status': 'exists_in_other_library'}], owner_display='Persival')
        b = self.playlist('B', [self.done('bia', T + 1100)])
        r = analytics.compute(self.base, [a, b], T + DAY)
        self.assertEqual(r['agora_na_lista'], {
            'playlists': 2, 'faixas': 5, 'baixadas': 3, 'ja_tenho': 1, 'faltam': 1, 'voce_tem': 4, 'grupos': [
                {'id': 'busca', 'rotulo': 'Esperando busca', 'valor': 1,
                 'saidas': [{'id': 'nao_achada', 'rotulo': 'não achadas até agora', 'valor': 1}]}]})
        self.assertEqual(r['tempos']['ate_baixar'], {'media': 500, 'mediana': 300, 'casos': 3})
        self.assertEqual([(u['usuario'], u['musicas'], u['tentativas']) for u in r['usuarios']], [('ana', 2, 0), ('bia', 1, 0)])
        self.assertEqual((r['por_volta'], r['playlists'][0]['dono'], r['log_desde']), ([2, 0, 1, 0, 0], 'Persival', None))
        self.assertEqual(sum(r['por_hora']), 3)
        self.assertEqual(sum(p['valor'] for p in r['por_data']['pontos']), 3)

    def test_periodo_filtra_o_que_aconteceu_mas_nao_a_situacao(self):
        root = self.playlist('A', [self.done('ana', T), self.done('bia', T + 40 * DAY)])
        r = analytics.compute(self.base, [root], T + 41 * DAY, 7)
        self.assertEqual((r['agora_na_lista']['baixadas'], r['periodo']['baixadas'], r['periodo']['usuarios']), (2, 1, 1))
        self.assertEqual(len(r['por_data']['pontos']), 8)
        self.assertEqual(analytics.compute(self.base, [root], T + 200 * DAY)['por_data']['por'], 'mes')

    def test_falhas_espera_e_velocidade_por_usuario(self):
        root = self.playlist('A', [self.done('bia', T + 60)], [
            ev('download_pedido', T, usuario='ana', tamanho=9), ev('download_pedido', T, usuario='bia', tamanho=10_000_000),
            ev('download_falhou', T, usuario='ana', motivo='Completed, Rejected'),
            ev('download_comecou', T + 50, usuario='bia'), ev('baixada', T + 60, usuario='bia')])
        r = analytics.compute(self.base, [root], T + 100)
        bia, ana = r['usuarios']
        self.assertEqual((bia['entregues'], bia['tentativas'], bia['espera'], bia['velocidade']), (1, 1, 50, 1_000_000))
        self.assertEqual((ana['musicas'], ana['entregues'], ana['tentativas']), (0, 0, 1))
        self.assertEqual(r['falhas'], [{'motivo': 'O usuário recusou o envio', 'valor': 1}])
        self.assertEqual(r['pedidos'], {'entregues': 1, 'falhas': 1})

    def test_desistencia_nossa_nao_conta_contra_o_usuario(self):
        def one(reason):
            return analytics.attempts([ev('download_pedido', T, usuario='ana'), ev('voltou_para_busca', T + 9, motivo=reason)])[0]
        self.assertEqual(one('manual_fila_remota')['desfecho'], 'cancelado')
        self.assertEqual(one('fila_remota_parada')['desfecho'], 'falhou')

    def test_quedas_so_de_quem_estava_conectado(self):
        for index, (name, reason) in enumerate([
                ('painel_abriu', None), ('soulseek_desconectou', 'sem_login'), ('soulseek_conectou', None),
                ('soulseek_desconectou', 'sem_login'), ('soulseek_conectou', None),
                ('soulseek_desconectou', 'liberado_pelo_usuario'), ('soulseek_conectou', None), ('painel_abriu', None),
                ('soulseek_desconectou', 'slskd_fora_do_ar')]):
            eventos.record_general(self.base, name, T + index, motivo=reason)
        self.assertEqual(analytics.compute(self.base, [], T + 99)['quedas'], 1)

    def test_tudo_soma_as_baixadas_e_bate_com_o_painel(self):
        import painel_estado
        roots = [self.playlist('A', [self.done('ana', T + 9), self.done(None, None), {'status': 'needs_review'}, {'status': 'queued'}]),
                 self.playlist('B', [self.done('bia', T - 50), {'status': 'exists_in_other_library'}, {'status': 'notfound'}])]
        r = analytics.compute(self.base, roots, T + 99)
        geral, n = r['agora_na_lista'], r['periodo']['baixadas']
        self.assertEqual((n, geral['baixadas']), (3, 3))
        self.assertEqual(sum(u['musicas'] for u in r['usuarios']) + r['periodo']['sem_usuario'], n)
        self.assertEqual(sum(f['valor'] for f in r['formatos']), n)
        self.assertEqual(sum(r['por_volta']), n)
        self.assertEqual(geral['ja_tenho'] + geral['baixadas'] + geral['faltam'], geral['faixas'])
        for root, linha in zip(roots, r['playlists']):
            b = painel_estado.playlist_state(root, T)['balanco']
            self.assertEqual((linha['faixas'], linha['ja_tenho'], linha['baixadas'], linha['faltam']),
                             (b['total'], b['ja_tenho'], b['baixadas'], b['faltam']))
        for campo in ('faixas', 'ja_tenho', 'baixadas', 'faltam'):
            self.assertEqual(sum(linha[campo] for linha in r['playlists']), geral[campo])

    def test_arquivo_que_chegou_mas_foi_trocado_nao_conta_como_certo(self):
        log = []
        for i, name in enumerate(('ana', 'bia')):
            log += [ev('download_pedido', T + i * 10, usuario=name), ev('transferencia_terminou', T + i * 10 + 5, usuario=name)]
        self.assertEqual([a['desfecho'] for a in analytics.attempts(log)], ['falhou', 'baixada'])

    def test_vazio_nao_quebra(self):
        r = analytics.compute(self.base, [self.playlist('A', [])], T, 30)
        self.assertEqual((r['usuarios'], r['por_data']['pontos'], r['tempos']['espera']['media']), ([], [], None))


if __name__ == '__main__':
    unittest.main()
