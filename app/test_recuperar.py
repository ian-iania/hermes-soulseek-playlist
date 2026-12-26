import contextlib
import datetime
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import analytics
import eventos
import recuperar

T = 1_790_000_000.0


def utc(ts):
    return None if ts is None else datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')


class RecuperarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.db = self.base / 'transfers.db'
        self.sql("CREATE TABLE Batches (Id TEXT, SearchId TEXT)",
                 "CREATE TABLE Transfers (Id TEXT, BatchId TEXT, Username TEXT, Direction TEXT, Filename TEXT, Size INT, "
                 "StateDescription TEXT, RequestedAt TEXT, StartedAt TEXT, EndedAt TEXT, BytesTransferred INT, AverageSpeed REAL)")

    def sql(self, *statements, values=()):
        with contextlib.closing(sqlite3.connect(self.db)) as connection, connection:
            for statement in statements:
                connection.execute(statement, values)

    def transfer(self, batch, user, state, asked, started, ended, search=None, file='a.mp3', speed=2_000_000.0):
        self.sql("INSERT INTO Batches VALUES (?, ?)", values=(batch, search))
        self.sql("INSERT INTO Transfers VALUES (?,?,?,'Download',?,?,?,?,?,?,?,?)", values=(
            't-' + batch, batch, user, file, 100, 'Completed, ' + state, utc(asked), utc(started), utc(ended),
            100 if started else 0, speed))

    def playlist(self, name, record, events=()):
        root = self.base / name
        root.mkdir()
        (root / 'playlist.json').write_text(json.dumps({'tracks': [{'position': 1, 'spotify_id': 'x', 'title': 'F'}]}))
        (root / 'progresso.json').write_text(json.dumps({'tracks': {'1': record}}))
        eventos._append(root / eventos.LOG_FILE, events)
        return root

    def names(self, root):
        return [(e['evento'], e.get('usuario'), e['ts']) for e in eventos.read(root) if e['origem'] == 'recuperado']

    def test_download_antigo_ganha_horarios_exatos_e_nao_repete(self):
        c = {'username': 'bia', 'filename': 'b.mp3'}
        root = self.playlist('A', {'status': 'completed_verified', 'verified_at': T + 60, 'candidate': c,
                                   'attempts': [{'batch_id': 'B1', 'candidate': {'username': 'ana', 'filename': 'a.mp3'}},
                                                {'batch_id': 'b2', 'candidate': c}],
                                   'errors': [{'phase': 'fila_parada'}]},
                             [eventos._event('baixada', T + 60, 'reconstruido', posicao=1, usuario='bia')])
        self.transfer('b1', 'ana', 'Cancelled', T, None, T + 10)
        self.transfer('b2', 'bia', 'Succeeded', T + 11, T + 20, T + 50, file='b.mp3')
        self.assertEqual(recuperar.run([root], self.db), {'novos': {'A': 6}, 'sem_dono': 0})
        self.assertEqual(self.names(root), [
            ('download_pedido', 'ana', T), ('trocou_de_usuario', 'ana', T + 10), ('download_pedido', 'bia', T + 11),
            ('download_comecou', 'bia', T + 20), ('transferencia_terminou', 'bia', T + 50)])
        self.assertEqual(recuperar.run([root], self.db)['novos'], {'A': 0})
        r = analytics.compute(self.base, [root], T + 99)
        bia = r['usuarios'][0]
        self.assertEqual((bia['entregues'], bia['tentativas'], bia['espera'], bia['velocidade']), (1, 1, 9, 2_000_000))
        self.assertEqual((r['tempos']['transferencia']['media'], r['pedidos'], r['buscas']['achou']),
                         (30, {'entregues': 1, 'falhas': 1}, 1))

    def test_hora_da_reconferencia_e_trocada_pela_do_download(self):
        original = self.base / 'original.mp3'
        original.write_bytes(b'x')
        os.utime(original, (T + 40, T + 40))
        antiga = [eventos._event('baixada', T + 90_000, 'reconstruido', posicao=1, usuario='ana')]
        record = {'status': 'completed_verified', 'verified_at': T + 90_000, 'source_path': str(original),
                  'candidate': {'username': 'ana'}, 'attempts': [{'batch_id': 'b1'}]}
        com, sem = self.playlist('A', record, antiga), self.playlist('B', dict(record, attempts=[]), antiga)
        self.transfer('b1', 'ana', 'Succeeded', T, T + 6, T + 30)
        for _ in range(2):   # a segunda vez não mexe de novo
            recuperar.run([com, sem], self.db)
        def baixada(root):
            (event,) = [e for e in eventos.read(root) if e['evento'] == 'baixada']
            return event['ts'], event['detalhes']['fonte_da_hora'], event['detalhes']['conferida_em'][:10]
        dia = datetime.datetime.fromtimestamp(T + 90_000).date().isoformat()
        self.assertEqual((baixada(com), baixada(sem)), ((T + 30, 'slskd', dia), (T + 40, 'arquivo', dia)))
        hora = datetime.datetime.fromtimestamp(T + 30).hour
        self.assertEqual(analytics.compute(self.base, [com], T + 99_999)['por_hora'][hora], 1)

    def test_visto_ao_vivo_so_ganha_o_que_faltava(self):
        root = self.playlist('A', {'status': 'completed_verified', 'attempts': [{'batch_id': 'b1'}]}, [
            eventos._event('achada', T + 1, 'observado', posicao=1),
            eventos._event('download_pedido', T + 1, 'observado', posicao=1, usuario='ana'),
            eventos._event('download_comecou', T + 7, 'observado', posicao=1, usuario='ana'),
            eventos._event('baixada', T + 31, 'exato', posicao=1, usuario='ana')])
        self.transfer('b1', 'ana', 'Succeeded', T, T + 6, T + 30)
        recuperar.run([root], self.db)
        self.assertEqual(self.names(root), [('transferencia_terminou', 'ana', T + 30)])
        self.assertEqual(analytics.compute(self.base, [root], T + 99)['pedidos'], {'entregues': 1, 'falhas': 0})

    def test_volta_antiga_e_reconhecida_pela_busca(self):
        root = self.playlist('A', {'status': 'pending', 'retry_history': [
            {'at': T + 100, 'status': 'transfer_failed', 'attempts': 1, 'errors': [{'phase': 'transfer_failed'}], 'reason': 'automatica'}]})
        folder = root / 'buscas' / 'historico' / '001-x'
        folder.mkdir(parents=True)
        (folder / '001-attempt1-state.json').write_text(json.dumps({'id': 'S1'}))
        self.transfer('zz', 'ana', 'Rejected', T, None, T + 2, search='s1')
        recuperar.run([root], self.db)
        self.assertEqual([n for n, _, _ in self.names(root)], ['download_pedido', 'download_falhou'])
        self.assertEqual(analytics.compute(self.base, [root], T + 200)['falhas'],
                         [{'motivo': 'O usuário recusou o envio', 'valor': 1}])

    def test_dono_incerto_fica_de_fora(self):
        c = {'candidate': {'username': 'ana', 'filename': 'a.mp3'}}
        roots = [self.playlist('A', c), self.playlist('B', c)]
        self.transfer('q', 'ana', 'Succeeded', T, T, T + 1)
        self.assertEqual(recuperar.run(roots, self.db), {'novos': {'A': 0, 'B': 0}, 'sem_dono': 1})

    def test_download_de_outra_instalacao_nao_entra(self):
        c = {'username': 'ana', 'filename': 'a.mp3'}
        root = self.playlist('A', {'status': 'completed_verified', 'candidate': c, 'attempts': [{'batch_id': 'meu', 'candidate': c}]})
        self.transfer('teste', 'ana', 'Succeeded', T - 900, T - 899, T - 890)   # mesmo usuário e arquivo, outro lote
        self.transfer('meu', 'ana', 'Succeeded', T, T + 1, T + 9)
        self.assertEqual(recuperar.run([root], self.db)['sem_dono'], 1)
        self.assertEqual({e['transferencia'] for e in eventos.read(root) if e.get('transferencia')}, {'t-meu'})

    def test_regra_nova_refaz_o_recuperado_e_preserva_o_resto(self):
        c = {'username': 'ana', 'filename': 'a.mp3'}
        conferida = eventos._event('x', T + 5000)['hora']
        root = self.playlist('A', {'status': 'completed_verified', 'candidate': c, 'attempts': [{'batch_id': 'meu', 'candidate': c}]}, [
            eventos._event('pausada', T + 1),
            eventos._event('download_pedido', T + 3000, 'recuperado', posicao=1, usuario='ana', transferencia='t-teste'),
            eventos._event('baixada', T + 3009, 'reconstruido', posicao=1, usuario='ana', detalhes={'conferida_em': conferida, 'fonte_da_hora': 'slskd'})])
        (root / eventos.STATE_FILE).write_text(json.dumps({'v': 1, 'busca_ate': 0, 'faixas': {}}))
        self.transfer('meu', 'ana', 'Succeeded', T, T + 1, T + 9)
        self.transfer('teste', 'ana', 'Succeeded', T + 3000, T + 3001, T + 3009)
        recuperar.run([root], self.db)
        antes = eventos.read(root)
        self.assertEqual([e['ts'] for e in antes if e['evento'] == 'baixada'], [T + 9])
        self.assertEqual([e['evento'] for e in antes if e['origem'] == 'exato'], ['pausada'])
        self.assertNotIn('t-teste', [e.get('transferencia') for e in antes])
        eventos.observe(root, T + 9999)   # a marca da regra sobrevive à próxima foto
        self.assertEqual(json.loads((root / eventos.STATE_FILE).read_text())['recuperacao'], recuperar.RULES)
        self.assertEqual(recuperar.run([root], self.db)['novos'], {'A': 0})

    def test_cancelado_por_nos_nao_pesa_contra_o_usuario(self):
        def one(reason):
            log = [eventos._event('download_pedido', T, 'recuperado', usuario='ana'),
                   eventos._event('download_cancelado', T + 9, 'recuperado', usuario='ana', motivo=reason)]
            return analytics.attempts(log)[0]['desfecho']
        self.assertEqual((one(None), one('manual'), one('fila_remota_parada')), ('cancelado', 'cancelado', 'falhou'))

    def test_sem_banco_e_datas_do_slskd(self):
        self.assertEqual(recuperar.transfers(self.base / 'nao-existe.db'), [])
        self.assertEqual(recuperar._utc('2026-12-26 04:56:21.5451880'), recuperar._utc('2026-12-26T04:56:21.545188Z'))
        self.assertIsNone(recuperar._utc('ontem'))


if __name__ == '__main__':
    unittest.main()
