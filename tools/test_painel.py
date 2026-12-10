import json
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import painel  # noqa: E402
import painel_estado  # noqa: E402
import retry_policy  # noqa: E402

NOW = time.time()


def make_playlist(base, name='Minha', statuses=(), authorized=False, output_dir=None):
    root = Path(base) / name
    (root / 'app').mkdir(parents=True)
    tracks = [{'position': i, 'spotify_id': f'id{i}', 'title': f'Faixa {i}', 'artists_display': 'Artista',
               'duration_ms': 1000, 'duration_display': '0:01'} for i in range(1, len(statuses) + 1)]
    (root / 'playlist.json').write_text(json.dumps({'playlist_name': name, 'tracks': tracks}))
    criteria = {'automatic_download_enabled': authorized, 'user_authorized_downloads': authorized}
    if output_dir:
        criteria['output_dir'] = output_dir
    (root / 'criterios_busca.json').write_text(json.dumps(criteria))
    records = {}
    for i, status in enumerate(statuses, 1):
        record = {'position': i, 'spotify_id': f'id{i}'}
        record.update(status if isinstance(status, dict) else {'status': status})
        records[str(i)] = record
    if statuses:
        (root / 'progresso.json').write_text(json.dumps({'tracks': records}))
    return root


class EstadoTests(unittest.TestCase):
    def test_groups_kpis_and_requeued_count(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_playlist(temp, statuses=[
                'completed_verified', 'downloading', 'queued', 'queued_pending',
                {'status': 'pending', 'retry_count': 2},
                {'status': 'notfound', 'next_retry_at': NOW + 60},
                {'status': 'transfer_failed', 'retry_exhausted': True},
                'needs_review', 'exists_in_other_library', 'local_conflict'])
            state = painel_estado.playlist_state(root, NOW)
            k = state['indicadores']
            self.assertEqual((k['total'], k['prontas'], k['baixando'], k['na_fila'], k['fila_parada']), (10, 1, 1, 2, 1))
            self.assertEqual((k['procurando'], k['voltaram_fila'], k['aguardando_rebusca']), (1, 1, 1))
            self.assertEqual((k['nao_encontradas'], k['revisao'], k['puladas']), (2, 1, 1))
            self.assertEqual(sum(s['valor'] for s in state['segmentos']), 10)
            self.assertEqual(state['proxima_rebusca'], NOW + 60)
            self.assertEqual(state['situacao'], 'nao_iniciada')
            labels = {t['posicao']: t['rotulo'] for t in state['faixas']}
            self.assertIn('desistiu', labels[7])

    def test_new_playlist_has_work_and_finished_one_does_not(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertTrue(painel_estado.has_work(make_playlist(temp, 'Nova')))
            self.assertFalse(painel_estado.has_work(make_playlist(temp, 'Feita', ['completed_verified', 'notfound'])))
            self.assertTrue(painel_estado.has_work(make_playlist(temp, 'Andando', ['completed_verified', 'pending'])))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = make_playlist(self.base, statuses=['notfound', 'completed_verified'],
                                  output_dir=str(self.base / 'Prontas'))
        self.opened, self.imported = [], []

        def importer(base, link, destino):
            self.imported.append((link, destino))
            return {'pasta': 'X', 'faixas': 1}
        self.changed = []
        test = self

        class Conta:
            @staticmethod
            def current_username():
                return test.changed[-1][0] if test.changed else None

            @staticmethod
            def change(usuario, senha):
                painel.slskd_conta.validate(usuario, senha)
                test.changed.append((usuario, senha))
                return usuario

            @staticmethod
            def restart():
                test.changed.append(('restart', None))
        self.painel = painel.Painel(self.base, None, port=0, chooser=lambda initial: '/Users/x/DJ',
                                    opener=self.opened.append, importer=importer, conta=Conta)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), painel.make_handler(self.painel))
        self.painel.port = self.server.server_address[1]
        self.server.RequestHandlerClass = painel.make_handler(self.painel)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def call(self, method, path, body=None, host=None, headers=None):
        conn = HTTPConnection('127.0.0.1', self.painel.port, timeout=5)
        hdrs = {'Host': host or f'127.0.0.1:{self.painel.port}'}
        if body is not None:
            hdrs.update({'Content-Type': 'application/json', 'X-Painel': '1'})
        hdrs.update(headers or {})
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdrs)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, (json.loads(data) if response.getheader('Content-Type', '').startswith('application/json') else data)

    def test_serves_page_and_state(self):
        status, page = self.call('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'Soulseek Playlist', page)
        status, state = self.call('GET', '/api/estado')
        self.assertEqual(status, 200)
        self.assertEqual([p['pasta'] for p in state['playlists']], ['Minha'])
        status, detail = self.call('GET', '/api/playlist?pasta=Minha')
        self.assertEqual(len(detail['faixas']), 2)

    def test_rejects_foreign_host_and_posts_without_custom_header(self):
        self.assertEqual(self.call('GET', '/api/estado', host='evil.example:80')[0], 403)
        conn = HTTPConnection('127.0.0.1', self.painel.port, timeout=5)
        conn.request('POST', '/api/pausar', body='{"pasta":"Minha"}',
                     headers={'Host': f'127.0.0.1:{self.painel.port}', 'Content-Type': 'text/plain'})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()
        self.assertFalse((self.root / 'PARAR').exists())

    def test_rejects_path_traversal(self):
        for pasta in ('../etc', '.hidden', '', 'Minha/../Minha', 'Inexistente'):
            self.assertEqual(self.call('POST', '/api/pausar', {'pasta': pasta})[0], 404, pasta)

    def test_start_pause_and_retry_actions(self):
        self.assertEqual(self.call('POST', '/api/iniciar', {'pasta': 'Minha'})[0], 200)
        criteria = json.loads((self.root / 'criterios_busca.json').read_text())
        self.assertTrue(criteria['automatic_download_enabled'] and criteria['user_authorized_downloads'])
        self.assertTrue(painel.is_active(self.root))
        self.call('POST', '/api/pausar', {'pasta': 'Minha'})
        self.assertFalse(painel.is_active(self.root))
        self.call('POST', '/api/iniciar', {'pasta': 'Minha'})
        self.assertFalse((self.root / 'PARAR').exists())
        self.assertEqual(self.call('POST', '/api/rebuscar', {'pasta': 'Minha', 'posicoes': [1]})[0], 200)
        self.assertEqual(json.loads((self.root / retry_policy.REQUEST_FILE).read_text())['positions'], [1])
        self.assertEqual(self.call('POST', '/api/rebuscar', {'pasta': 'Minha', 'posicoes': ['x']})[0], 400)

    def test_soulseek_account_form_never_returns_the_password(self):
        status, result = self.call('POST', '/api/conta-soulseek', {'usuario': 'dj teste', 'senha': 's3gr3d0'})
        self.assertEqual((status, result), (200, {'ok': True, 'usuario': 'dj teste'}))
        self.assertEqual(self.changed, [('dj teste', 's3gr3d0')])
        status, state = self.call('GET', '/api/estado')
        self.assertEqual(state['slskd']['usuario'], 'dj teste')
        self.assertNotIn('s3gr3d0', json.dumps(state))
        status, result = self.call('POST', '/api/conta-soulseek', {'usuario': '', 'senha': 'x'})
        self.assertEqual(status, 400)
        self.assertIn('nome de usuário', result['erro'])

    def test_reconnect_restarts_slskd(self):
        status, result = self.call('POST', '/api/reconectar', {})
        self.assertEqual((status, result), (200, {'ok': True}))
        self.assertEqual(self.changed, [('restart', None)])

    def test_page_warns_about_private_playlists_and_shared_accounts(self):
        page = (Path(painel.__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('precisa estar pública', page)
        self.assertIn('uma conexão por conta', page)
        self.assertIn('docs/PROBLEMAS.md', page)

    def test_import_folder_picker_and_open(self):
        status, result = self.call('POST', '/api/escolher-pasta', {})
        self.assertEqual(result, {'caminho': '/Users/x/DJ', 'cancelado': False})
        self.call('POST', '/api/importar', {'link': 'L', 'destino': '/Users/x/DJ'})
        self.assertEqual(self.imported, [('L', '/Users/x/DJ')])
        self.assertEqual(self.call('POST', '/api/abrir', {'pasta': 'Minha', 'alvo': 'destino'})[0], 404)
        (self.base / 'Prontas').mkdir()
        self.assertEqual(self.call('POST', '/api/abrir', {'pasta': 'Minha', 'alvo': 'destino'})[0], 200)
        self.assertEqual(self.opened, [self.base / 'Prontas'])


class FakeApi:
    def __init__(self, logged=True):
        self.logged, self.cancelled, self.calls = logged, [], []

    def request(self, method, path, payload=None):
        self.calls.append((method, path))
        return {'server': {'isLoggedIn': self.logged}}

    def cancel(self, username, transfer_id):
        self.cancelled.append((username, transfer_id))


class FakeProcess:
    def __init__(self, command, **kwargs):
        self.command = command

    def wait(self):
        return 0

    def poll(self):
        return 0


class FakeConta:
    def __init__(self, usuario='dj'):
        self.usuario, self.restarts = usuario, 0

    def current_username(self):
        return self.usuario

    def restart(self):
        self.restarts += 1


class WorkerTests(unittest.TestCase):
    def worker(self, base, logged=True, conta=None):
        runs = []
        def popen(command, **kwargs):
            runs.append(Path(command[3]).name)
            return FakeProcess(command)
        self.api = FakeApi(logged)
        return painel.Worker(base, api_factory=lambda: self.api, popen=popen,
                             conta=conta or FakeConta()), runs

    def cycle_at(self, worker, t):
        with mock.patch.object(painel, 'now', lambda: t):
            worker.slskd['verificado_em'] = None
            worker.cycle()

    def test_reconnects_automatically_with_saved_account_when_there_is_work(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A', ['pending'], authorized=True)
            conta = FakeConta()
            worker, runs = self.worker(temp, logged=False, conta=conta)
            self.cycle_at(worker, 1000)
            self.assertEqual(conta.restarts, 0)   # 30 s para o próprio slskd tentar
            self.cycle_at(worker, 1030)
            self.assertEqual(conta.restarts, 1)   # reinicia o slskd, que entra com a conta gravada
            self.assertEqual(runs, [])            # só busca depois de conectado
            self.assertEqual(painel.Painel(Path(temp), worker, conta=conta).estado()['slskd']['reconexao']['estado'],
                             'tentando')
            self.api.logged = True
            self.cycle_at(worker, 1060)
            self.assertEqual(runs, ['A'])

    def test_no_reconnect_without_work_or_without_account(self):
        for statuses, usuario in ((['completed_verified'], 'dj'), (['pending'], None)):
            with tempfile.TemporaryDirectory() as temp:
                make_playlist(temp, 'A', statuses, authorized=True)
                conta = FakeConta(usuario=usuario)
                worker, _ = self.worker(temp, logged=False, conta=conta)
                for t in (1000, 1100, 1500):
                    self.cycle_at(worker, t)
                self.assertEqual(conta.restarts, 0)

    def test_runs_only_authorized_unpaused_playlists_with_work(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A-ativa', ['pending'], authorized=True)
            make_playlist(temp, 'B-sem-autorizacao', ['pending'])
            paused = make_playlist(temp, 'C-pausada', ['pending'], authorized=True)
            (paused / 'PARAR').write_text('')
            make_playlist(temp, 'D-concluida', ['completed_verified'], authorized=True)
            worker, runs = self.worker(temp)
            worker.cycle()
            self.assertEqual(runs, ['A-ativa'])
            worker.cycle()  # intervalo mínimo entre execuções da mesma playlist
            self.assertEqual(runs, ['A-ativa'])

    def test_waits_for_soulseek_login_but_still_schedules_retries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_playlist(temp, 'A', ['notfound'], authorized=True)
            worker, runs = self.worker(temp, logged=False)
            worker.cycle()
            self.assertEqual(runs, [])
            record = json.loads((root / 'progresso.json').read_text())['tracks']['1']
            self.assertIn('next_retry_at', record)

    def test_manual_retry_request_is_served_in_the_next_cycle(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_playlist(temp, 'A', ['notfound', 'completed_verified'], authorized=True)
            retry_policy.request(root, 'todas')
            worker, runs = self.worker(temp)
            worker.cycle()
            record = json.loads((root / 'progresso.json').read_text())['tracks']['1']
            self.assertEqual((record['status'], record['retry_count']), ('pending', 1))
            self.assertEqual(runs, ['A'])


if __name__ == '__main__':
    unittest.main()
