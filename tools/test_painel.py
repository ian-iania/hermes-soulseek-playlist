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
import playlist_import  # noqa: E402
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
            self.assertEqual((k['nao_encontradas'], k['revisao'], k['puladas'], k['ja_tenho']), (2, 1, 0, 1))
            self.assertEqual(sum(s['valor'] for s in state['segmentos']), 10)
            self.assertEqual(state['proxima_rebusca'], NOW + 60)
            self.assertEqual(state['situacao'], 'nao_iniciada')
            labels = {t['posicao']: t['rotulo'] for t in state['faixas']}
            self.assertIn('desistiu', labels[7])

    def test_balanco_soma_o_total_com_todos_os_status(self):
        statuses = list(painel_estado._GROUPS) + ['local_conflict', 'status_desconhecido']
        for status in sorted(retry_policy.RETRYABLE):
            statuses += [status, {'status': status, 'retry_exhausted': True}]
        statuses.append({'status': 'pending', 'retry_count': 3})
        with tempfile.TemporaryDirectory() as temp:
            state = painel_estado.playlist_state(make_playlist(temp, statuses=statuses), NOW)
        b, k = state['balanco'], state['indicadores']
        self.assertEqual((b['total'], b['baixadas'], b['ja_tenho']), (len(statuses), k['prontas'], k['ja_tenho']))
        self.assertEqual(b['ja_tenho'] + b['baixadas'] + b['faltam'], b['total'])
        self.assertEqual(sum(g['valor'] for g in b['grupos']), b['faltam'])   # nenhum motivo fica sem grupo
        for grupo in b['grupos']:
            self.assertEqual(sum(s['valor'] for s in grupo['saidas']), grupo['valor'])
            for saida in grupo['saidas']:   # clicar mostra exatamente o número escrito
                self.assertEqual(sum(f['saida'] == saida['id'] for f in state['faixas']), saida['valor'])

    def test_balanco_do_caso_que_confundia(self):
        statuses = ['completed_verified'] * 40 + ['queued_pending'] * 6 + ['transfer_failed'] * 3 + ['notfound']
        with tempfile.TemporaryDirectory() as temp:
            b = painel_estado.playlist_state(make_playlist(temp, statuses=statuses), NOW)['balanco']
        self.assertEqual((b['total'], b['ja_tenho'], b['baixadas'], b['faltam']), (50, 0, 40, 10))
        self.assertEqual([(g['id'], g['valor']) for g in b['grupos']], [('andamento', 6), ('busca', 4)])

    def test_situacao_separa_nao_achada_de_falha_e_de_rebusca(self):
        saida = painel_estado.funnel_exit
        self.assertEqual(saida({'status': 'pending'}), 'nao_procurada')
        self.assertEqual(saida({'status': 'pending', 'retry_count': 1}), 'rebuscando')
        self.assertEqual(saida({'status': 'notfound'}), 'nao_achada')
        self.assertEqual(saida({'status': 'transfer_failed'}), 'falhou')
        self.assertEqual(saida({'status': 'validation_failed', 'retry_exhausted': True}), 'falhou_fim')
        self.assertEqual(saida(None), 'nao_procurada')

    def test_new_playlist_has_work_and_finished_one_does_not(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertTrue(painel_estado.has_work(make_playlist(temp, 'Nova')))
            self.assertFalse(painel_estado.has_work(make_playlist(temp, 'Feita', ['completed_verified', 'notfound'])))
            self.assertTrue(painel_estado.has_work(make_playlist(temp, 'Andando', ['completed_verified', 'pending'])))


class ServerFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = make_playlist(self.base, statuses=['notfound', 'completed_verified'],
                                  output_dir=str(self.base / 'Prontas'))
        self.opened, self.imported = [], []
        self.fresh = lambda: (_ for _ in ()).throw(AssertionError('lista_fetch não configurado'))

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
                                    opener=self.opened.append, importer=importer, conta=Conta,
                                    lista_fetch=lambda *a, **k: test.fresh())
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



class ServerTests(ServerFixture, unittest.TestCase):
    def test_player_le_so_audio_da_playlist(self):
        saida = self.base / 'entrega'
        saida.mkdir()
        som = saida / 'teste.mp3'
        som.write_bytes(b'ID3teste')
        make_playlist(self.base, 'Player', [{'status': 'completed_verified', 'final_path': str(som)}],
                      output_dir=str(saida))
        args = {'pasta': 'Player', 'posicao': 1}
        self.assertEqual(self.call('POST', '/api/ouvir', args), (200, b'ID3teste'))
        self.assertEqual(self.call('POST', '/api/ouvir', dict(args, posicao=9))[0], 404)
        self.assertEqual(self.call('POST', '/api/ouvir', args, headers={'X-Painel': '0'})[0], 403)
        som.unlink()
        som.symlink_to(self.base / 'Player' / 'playlist.json')
        self.assertEqual(self.call('POST', '/api/ouvir', args)[0], 404)

    def test_player_sem_servico_externo(self):
        status, page = self.call('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'1.13.0', page)
        self.assertIn(b'/api/ouvir', page)
        self.assertNotIn(b'127.0.0.1:8766', page)
        self.assertIn('Adicionar faixas', page.decode())
        self.assertIn(b'Recarregar', page)

    def test_serves_page_and_state(self):
        status, page = self.call('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(painel.NOME_APP.encode(), page)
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

    def test_paginas_tem_a_marca_e_nada_de_fora(self):
        pasta = Path(painel.__file__).parent / 'painel'
        for nome in ('index.html', 'analytics.html', 'ajuda.html'):
            page = (pasta / nome).read_text(encoding='utf-8')
            self.assertIn('data:image/svg+xml,', page, nome)          # ícone da aba embutido
            self.assertNotIn('fonts.googleapis', page, nome)          # o painel não busca nada na internet
        self.assertIn('class="marca"', (pasta / 'index.html').read_text(encoding='utf-8'))
        self.assertTrue((pasta / 'marca' / 'garimpo.icns').read_bytes().startswith(b'icns'))

    def test_page_warns_about_private_playlists_and_shared_accounts(self):
        page = (Path(painel.__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('precisa estar pública', page)
        self.assertIn('uma conexão por conta', page)
        self.assertIn('docs/PROBLEMAS.md', page)

    def test_destino_padrao_sugerido(self):
        import json as _json
        from pathlib import Path as _P
        home_default = str(_P.home() / 'Music' / 'Garimpo Digital')
        self.assertEqual(self.call('GET', '/api/estado')[1]['destino_padrao'], home_default)
        criteria = self.base / 'Minha' / 'criterios_busca.json'
        criteria.write_text(_json.dumps({'output_dir': '/Users/x/DJ/Minha'}), encoding='utf-8')
        self.assertEqual(self.call('GET', '/api/estado')[1]['destino_padrao'], '/Users/x/DJ')
        criteria.write_text(_json.dumps({'output_dir': '/Users/x/Minha/Prontas para Rekordbox'}), encoding='utf-8')
        self.assertEqual(self.call('GET', '/api/estado')[1]['destino_padrao'], home_default)   # padrão antigo: não serve de base

    def test_choose_folder_runs_in_front(self):
        calls = []
        def fake(cmd, **kw):
            calls.append(cmd)
            return type('R', (), {'returncode': 0, 'stdout': '/Users/x/DJ/\n', 'stderr': ''})()
        self.assertEqual(painel.choose_folder(None, run=fake), '/Users/x/DJ')
        joined = ' '.join(calls[0])
        self.assertIn('System Events', joined)
        self.assertIn('choose folder', joined)

    def test_compartilhamento_toggle_and_state(self):
        status, result = self.call('GET', '/api/estado')
        self.assertEqual(result['compartilhamento'], {'ativo': True, 'pastas': []})
        self.assertEqual(self.call('POST', '/api/compartilhamento', {'ativo': 'sim'})[0], 400)
        status, result = self.call('POST', '/api/compartilhamento', {'ativo': False})
        self.assertEqual(status, 200)
        self.assertFalse(self.call('GET', '/api/estado')[1]['compartilhamento']['ativo'])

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

    def stop(self):
        self.stops = getattr(self, 'stops', 0) + 1


class WorkerFixture:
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



class WorkerTests(WorkerFixture, unittest.TestCase):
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

    def test_shares_delivery_folders_and_restarts_slskd_once(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A', ['pending'], authorized=True)
            cfg = Path(temp) / 'slskd.yml'
            cfg.write_text('shares:\n  directories: []\nweb:\n  port: 1\n', encoding='utf-8')
            conta = FakeConta()
            worker, runs = self.worker(temp, logged=True, conta=conta)
            worker.shares_config = cfg
            self.cycle_at(worker, 1000)
            self.assertEqual(conta.restarts, 1)
            self.assertEqual(len(painel.slskd_conta.read_shares(cfg)), 1)
            self.cycle_at(worker, 1100)
            self.assertEqual(conta.restarts, 1)   # nada novo: não reinicia de novo
            self.assertEqual(len(painel.slskd_conta.read_shares(cfg)), 1)

    def test_shares_are_turned_off_if_slskd_does_not_come_back(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A', ['pending'], authorized=True)
            cfg = Path(temp) / 'slskd.yml'
            cfg.write_text('shares:\n  directories: []\nweb:\n  port: 1\n', encoding='utf-8')
            worker, runs = self.worker(temp, logged=True)
            worker.shares_config = cfg
            self.cycle_at(worker, 1000)
            self.api.fail = True
            worker.api_factory = mock.Mock(side_effect=OSError)
            worker._api = None
            self.cycle_at(worker, 1100)   # 100 s depois: slskd fora do ar
            self.assertFalse(painel.compartilhamento.carregar(Path(temp))['ativo'])
            self.assertEqual(painel.slskd_conta.read_shares(cfg), [])

    def test_rejected_password_stops_automatic_reconnection(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A', ['pending'], authorized=True)
            cfg = Path(temp) / 'slskd.yml'
            cfg.write_text('soulseek:\n  username: "u"\n  password: "p"\n', encoding='utf-8')
            (Path(temp) / 'logs').mkdir()
            (Path(temp) / 'logs' / 'slskd-20261219.log').write_text(
                '[2026-12-19T14:54:53.813 ERR] Failed to reconnect: The server rejected login attempt: INVALIDPASS\n')
            conta = FakeConta()
            worker, runs = self.worker(temp, logged=False, conta=conta)
            worker.shares_config = cfg
            with mock.patch.object(painel.slskd_conta, 'restore_from_keychain', return_value=None):
                self.cycle_at(worker, 1000)
                self.cycle_at(worker, 1100)
                self.cycle_at(worker, 5000)
            self.assertLessEqual(conta.restarts, 1)   # no máximo o reinício do compartilhamento; nada de reconexão
            self.assertTrue(worker.senha_recusada)
            self.assertTrue(painel.Painel(Path(temp), worker, conta=conta).estado()['slskd']['senha_recusada'])
            self.assertEqual(runs, [])

    def test_rejected_password_is_restored_once_from_keychain(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A', ['pending'], authorized=True)
            cfg = Path(temp) / 'slskd.yml'
            cfg.write_text('soulseek:\n  username: "u"\n  password: "errada"\n', encoding='utf-8')
            (Path(temp) / 'logs').mkdir()
            (Path(temp) / 'logs' / 'slskd-20261219.log').write_text('[2026-12-19T14:54:53.813 ERR] INVALIDPASS\n')
            conta = FakeConta()
            worker, runs = self.worker(temp, logged=False, conta=conta)
            worker.shares_config = cfg
            with mock.patch.object(painel.slskd_conta, 'restore_from_keychain', return_value=('u', 'certa')):
                self.cycle_at(worker, 1000)
            self.assertEqual(painel.slskd_conta.current_password(cfg), 'certa')
            self.assertGreaterEqual(conta.restarts, 1)   # o reinício da senha (mais o do compartilhamento, que usa o mesmo yml)
            self.assertFalse(worker.senha_recusada)

    def test_liberar_stops_slskd_and_blocks_automatic_reconnection(self):
        with tempfile.TemporaryDirectory() as temp:
            make_playlist(temp, 'A', ['pending'], authorized=True)
            conta = FakeConta()
            worker, runs = self.worker(temp, logged=True, conta=conta)
            self.cycle_at(worker, 1000)
            worker.liberar()
            self.assertEqual((conta.stops, worker.liberado), (1, True))
            self.assertTrue(painel.Painel(Path(temp), worker, conta=conta).estado()['slskd']['liberado'])
            worker.api_factory = lambda: (_ for _ in ()).throw(OSError('slskd desligado'))   # slskd fora do ar
            runs.clear()
            for t in (1100, 1300, 2000, 5000):
                self.cycle_at(worker, t)
            self.assertEqual((conta.restarts, runs), (0, []))     # não reconecta nem busca enquanto liberado

    def test_liberar_refused_during_a_round_and_cleared_when_slskd_returns(self):
        with tempfile.TemporaryDirectory() as temp:
            conta = FakeConta()
            worker, _ = self.worker(temp, conta=conta)
            worker.process = object()
            with self.assertRaises(ValueError):
                worker.liberar()
            self.assertEqual(getattr(conta, 'stops', 0), 0)
            worker.process = None
            worker.liberar()
            self.cycle_at(worker, 100)            # o FakeApi está no ar de novo: alguém religou o slskd
            self.assertFalse(worker.liberado)

    def test_breaker_stops_slskd_after_ten_minutes_down_then_tries_once_after_the_wait(self):
        with tempfile.TemporaryDirectory() as temp:
            conta = FakeConta()
            worker, runs = self.worker(temp, logged=False, conta=conta)   # sem playlists: nada a buscar
            self.cycle_at(worker, 1000)
            self.cycle_at(worker, 1300)
            self.assertEqual(getattr(conta, 'stops', 0), 0)
            self.cycle_at(worker, 1600)                         # 10 min fora
            self.assertEqual(conta.stops, 1)
            est = painel.Painel(Path(temp), worker, conta=conta).estado()
            self.assertEqual(est['slskd']['reconexao']['estado'], 'espera')
            worker.api_factory = lambda: (_ for _ in ()).throw(OSError('slskd desligado'))
            for t in (1700, 2500, 3300):                        # durante a espera nada é religado
                self.cycle_at(worker, t)
            self.assertEqual(conta.restarts, 0)
            self.cycle_at(worker, 3401)                         # fim dos 30 min: uma tentativa
            self.assertEqual(conta.restarts, 1)
            self.cycle_at(worker, 3500)
            self.assertEqual(conta.restarts, 1)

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



class EdicaoServerTests(ServerFixture, unittest.TestCase):
    """Editar, excluir, fonte da playlist e ícones (o setUp é o mesmo do ServerTests)."""

    def catalog(self):
        return json.loads((self.root / 'playlist.json').read_text())

    def test_delete_requires_the_word_on_the_server_too(self):
        for word in (None, '', 'sim', 'excluí'):
            status, result = self.call('POST', '/api/excluir', {'pasta': 'Minha', 'posicao': 1, 'confirmacao': word})
            self.assertEqual(status, 400)
            self.assertIn('excluir', result['erro'])
        self.assertFalse(any(t.get('excluded') for t in self.catalog()['tracks']))
        status, result = self.call('POST', '/api/excluir', {'pasta': 'Minha', 'posicao': 1, 'confirmacao': ' Excluir '})
        self.assertEqual((status, result), (200, {'ok': True, 'aplicado': True}))
        self.assertTrue(self.catalog()['tracks'][0]['excluded'])
        state = self.call('GET', '/api/playlist?pasta=Minha')[1]
        self.assertEqual([f['posicao'] for f in state['faixas']], [2])
        self.assertEqual((state['indicadores']['total'], state['excluidas']), (1, 1))
        self.assertEqual(self.call('POST', '/api/excluir', {'pasta': 'Minha', 'posicao': 1, 'confirmacao': 'excluir'})[0], 400)
        self.assertEqual(self.call('POST', '/api/excluir', {'pasta': 'Minha', 'posicao': 9, 'confirmacao': 'excluir'})[0], 404)
        self.assertEqual(self.call('POST', '/api/excluir', {'pasta': 'Minha', 'posicao': '1', 'confirmacao': 'excluir'})[0], 400)

    def test_edit_renames_and_sends_the_track_back_to_the_search(self):
        status, result = self.call('POST', '/api/editar', {'pasta': 'Minha', 'posicao': 1,
                                                           'artistas': 'Novo, Outro', 'titulo': 'Nome Certo'})
        self.assertEqual((status, result), (200, {'ok': True, 'aplicado': True}))
        track = self.catalog()['tracks'][0]
        self.assertEqual((track['artists_display'], track['title']), ('Novo, Outro', 'Nome Certo'))
        record = json.loads((self.root / 'progresso.json').read_text())['tracks']['1']
        self.assertEqual(record['status'], 'pending')
        faixa = self.call('GET', '/api/playlist?pasta=Minha')[1]['faixas'][0]
        self.assertTrue(faixa['editada'])
        status, result = self.call('POST', '/api/editar', {'pasta': 'Minha', 'posicao': 2, 'artistas': 'A', 'titulo': 'B'})
        self.assertEqual(status, 400)
        self.assertIn('pronta', result['erro'])
        self.assertEqual(self.call('POST', '/api/editar', {'pasta': 'Minha', 'posicao': 1, 'artistas': '', 'titulo': 'B'})[0], 400)

    def test_edit_while_the_runner_runs_is_queued(self):
        with painel.runner.single_instance(self.root):
            status, result = self.call('POST', '/api/editar', {'pasta': 'Minha', 'posicao': 1, 'artistas': 'A', 'titulo': 'B'})
            self.assertEqual((status, result['aplicado']), (200, False))
            faixa = self.call('GET', '/api/playlist?pasta=Minha')[1]['faixas'][0]
            self.assertTrue(faixa['pendente'])
        painel.edicoes.apply(self.root)
        self.assertEqual(self.catalog()['tracks'][0]['title'], 'B')

    def test_state_reports_the_source_and_review_before_the_first_run(self):
        (self.base / 'Yt' / 'app').mkdir(parents=True)
        (self.base / 'Yt' / 'playlist.json').write_text(json.dumps({'source': 'youtube', 'playlist_name': 'Yt', 'tracks': [
            {'position': 1, 'source': 'youtube', 'source_id': 'v1', 'title': 'got house?', 'artists_display': '',
             'version_requires_review': True, 'review_reason': 'sem_artista', 'youtube_title': 'got house?',
             'youtube_url': 'https://www.youtube.com/watch?v=v1'}]}))
        (self.base / 'Yt' / 'criterios_busca.json').write_text('{}')
        state = self.call('GET', '/api/estado')[1]
        self.assertEqual({p['pasta']: p['fonte'] for p in state['playlists']}, {'Minha': 'spotify', 'Yt': 'youtube'})
        faixa = self.call('GET', '/api/playlist?pasta=Yt')[1]['faixas'][0]
        self.assertEqual((faixa['grupo'], faixa['rotulo']), ('revisao', 'Revisar: sem artista'))
        self.assertTrue(faixa['pode_editar'] and faixa['pode_excluir'])
        self.assertEqual(faixa['link'], 'https://www.youtube.com/watch?v=v1')

    def test_source_icons_are_optional_and_whitelisted(self):
        self.assertEqual(self.call('GET', '/fontes/youtube.svg')[0], 404)
        icons = Path(painel.FONTES)
        created = not icons.exists()
        icons.mkdir(parents=True, exist_ok=True)
        try:
            (icons / 'spotify.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
            self.assertEqual(self.call('GET', '/api/estado')[1]['icones_fonte'], {'spotify': 'spotify.svg'})
            status, body = self.call('GET', '/fontes/spotify.svg')
            self.assertEqual(status, 200)
            self.assertIn(b'<svg', body)
            for path in ('/fontes/../painel.py', '/fontes/outro.svg', '/fontes/spotify.html'):
                self.assertEqual(self.call('GET', path)[0], 404, path)
        finally:
            (icons / 'spotify.svg').unlink()
            if created:
                icons.rmdir()



class AtualizarRegrasServerTests(ServerFixture, unittest.TestCase):
    def test_old_playlist_can_be_updated_to_the_new_rules(self):
        state = self.call('GET', '/api/playlist?pasta=Minha')[1]
        self.assertFalse(state['regras_novas'])
        status, result = self.call('POST', '/api/atualizar-regras', {'pasta': 'Minha'})
        self.assertEqual((status, result['ok']), (200, True))
        self.assertTrue(self.call('GET', '/api/playlist?pasta=Minha')[1]['regras_novas'])
        self.assertTrue((self.root / 'app' / 'nomes_alternativos.py').is_file())
        self.assertTrue(Path(result['backup']).is_dir())
        page = (Path(painel.__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('Atualizar para as regras novas', page)

    def test_refused_during_a_round(self):
        with painel.runner.single_instance(self.root):
            status, result = self.call('POST', '/api/atualizar-regras', {'pasta': 'Minha'})
        self.assertEqual(status, 400)
        self.assertIn('Pausar', result['erro'])

class CatalogosServerTests(ServerFixture, unittest.TestCase):
    TOKEN = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd'

    def setUp(self):
        super().setUp()
        import io
        from urllib.error import HTTPError
        self.config = self.base / 'catalogos.json'
        self.painel.catalogos_path = self.config

        def opener(request, timeout=None):
            if request.get_header('Authorization') != 'Discogs token=' + self.TOKEN:
                raise HTTPError(request.full_url, 401, 'Unauthorized', {}, None)
            return io.BytesIO(json.dumps({'username': 'persival'}).encode())
        self.painel.catalogos_opener = opener

    def test_token_is_checked_saved_privately_and_never_returned(self):
        self.assertEqual(self.call('GET', '/api/estado')[1]['catalogos'], {'discogs': False, 'discogs_usuario': None})
        status, result = self.call('POST', '/api/catalogos', {'discogs_token': '  ' + self.TOKEN + ' '})
        self.assertEqual((status, result), (200, {'ok': True, 'discogs': True, 'discogs_usuario': 'persival'}))
        self.assertEqual(oct(self.config.stat().st_mode & 0o777), '0o600')
        estado = self.call('GET', '/api/estado')[1]
        self.assertEqual(estado['catalogos'], {'discogs': True, 'discogs_usuario': 'persival'})
        self.assertNotIn(self.TOKEN, json.dumps(estado))
        self.assertEqual(self.call('POST', '/api/catalogos', {'remover': True})[1], {'ok': True, 'discogs': False})
        self.assertFalse(self.config.exists())

    def test_wrong_or_malformed_token_is_refused_and_nothing_is_saved(self):
        status, result = self.call('POST', '/api/catalogos', {'discogs_token': 'Z' * 40})
        self.assertEqual(status, 400)
        self.assertIn('recusou', result['erro'])
        for bad in ('', 'curto', 'com espaço ' * 4, None, 123):
            self.assertEqual(self.call('POST', '/api/catalogos', {'discogs_token': bad})[0], 400)
        self.assertFalse(self.config.exists())

    def test_page_has_the_catalog_dialog(self):
        page = (Path(painel.__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('id="dlg-catalogos"', page)
        self.assertIn('type="password"', page)

class PalpiteServerTests(ServerFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.yt = self.base / 'Yt'
        (self.yt / 'app').mkdir(parents=True)
        (self.yt / 'playlist.json').write_text(json.dumps({'source': 'youtube', 'playlist_name': 'Yt', 'tracks': [
            {'position': 1, 'source': 'youtube', 'source_id': 'v1', 'title': 'Wait A Minute', 'artists_display': 'Ilkay Yeler',
             'artists': [{'name': 'Ilkay Yeler'}], 'duration_ms': 0, 'version_requires_review': True,
             'review_reason': 'sem_duracao', 'youtube_title': 'Ilkay Yeler - Wait A Minute'}]}))
        (self.yt / 'criterios_busca.json').write_text('{}')
        guess = {'artists': ['Ilkay Yeler'], 'artists_display': 'Ilkay Yeler', 'title': 'Wait A Minute',
                 'duration_ms': 375000, 'fontes': ['Deezer']}
        (self.yt / 'palpites.json').write_text(json.dumps({'faixas': {'1': {
            'titulo': 'Wait A Minute', 'consultado_em': 1, 'palpite': guess}}}))

    def test_guess_is_shown_and_accepted_with_one_click(self):
        faixa = self.call('GET', '/api/playlist?pasta=Yt')[1]['faixas'][0]
        self.assertEqual(faixa['palpite']['duration_ms'], 375000)
        self.assertTrue(faixa['sem_duracao'])
        status, result = self.call('POST', '/api/editar', {'pasta': 'Yt', 'posicao': 1, 'artistas': 'Ilkay Yeler',
                                                           'titulo': 'Wait A Minute'})
        self.assertEqual(status, 400)
        self.assertIn('duração', result['erro'])
        status, result = self.call('POST', '/api/editar', {'pasta': 'Yt', 'posicao': 1, 'artistas': ['Ilkay Yeler'],
                                                           'titulo': 'Wait A Minute', 'duracao': 375000, 'palpite': True})
        self.assertEqual((status, result['aplicado']), (200, True))
        track = json.loads((self.yt / 'playlist.json').read_text())['tracks'][0]
        self.assertEqual((track['duration_ms'], track['duration_from']), (375000, 'catalogo'))
        self.assertEqual(track['accepted_guess']['fontes'], ['Deezer'])
        faixa = self.call('GET', '/api/playlist?pasta=Yt')[1]['faixas'][0]
        self.assertIsNone(faixa['palpite'])
        self.assertEqual(faixa['duracao'], '6:15')

    def test_typed_duration_is_accepted(self):
        status, result = self.call('POST', '/api/editar', {'pasta': 'Yt', 'posicao': 1, 'artistas': 'Ilkay Yeler',
                                                           'titulo': 'Wait A Minute', 'duracao': '6:20'})
        self.assertEqual(status, 200)
        track = json.loads((self.yt / 'playlist.json').read_text())['tracks'][0]
        self.assertEqual((track['duration_ms'], track['duration_from']), (380000, 'usuario'))
        self.assertNotIn('accepted_guess', track)
        status, result = self.call('POST', '/api/editar', {'pasta': 'Minha', 'posicao': 1, 'artistas': 'A',
                                                           'titulo': 'B', 'duracao': '99:99'})
        self.assertEqual(status, 400)

    def test_page_has_the_guess_button_and_duration_field(self):
        page = self.call('GET', '/')[1].decode('utf-8')
        self.assertIn('Usar palpite', page)
        self.assertIn('editar-duracao', page)


class WorkerEdicaoTests(WorkerFixture, unittest.TestCase):
    def test_worker_asks_the_catalogs_for_guesses_in_every_playlist(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_playlist(temp, 'A', ['notfound'], authorized=False)
            worker, runs = self.worker(temp)
            seen = []
            with mock.patch.object(painel.palpites, 'update', lambda r: seen.append(Path(r).name) or 0):
                self.cycle_at(worker, 1000)
            self.assertEqual(seen, ['A'])
            with mock.patch.object(painel.palpites, 'update', side_effect=OSError('rede')):
                self.cycle_at(worker, 2000)   # erro nos catálogos não derruba o ciclo
            self.assertEqual(runs, [])

    def test_worker_applies_pending_edits_even_on_playlists_not_started(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_playlist(temp, 'A', ['notfound', 'pending'], authorized=False)
            painel.edicoes.request(root, {'op': 'excluir', 'position': 1})
            worker, runs = self.worker(temp)
            self.cycle_at(worker, 1000)
            catalog = json.loads((root / 'playlist.json').read_text())
            self.assertTrue(catalog['tracks'][0]['excluded'])
            self.assertEqual(runs, [])


if __name__ == '__main__':
    unittest.main()


class LiberarSoulseekServerTests(ServerFixture, unittest.TestCase):
    def test_without_worker_is_a_clear_error(self):
        status, r = self.call('POST', '/api/liberar-soulseek', {})
        self.assertEqual(status, 400)

    def test_calls_worker_and_reports_refusal(self):
        class W:
            liberado = False
            calls = 0

            def liberar(self):
                W.calls += 1
                if W.calls == 2:
                    raise ValueError('Há uma rodada de downloads em andamento.')
        self.painel.worker = W()
        self.assertEqual(self.call('POST', '/api/liberar-soulseek', {})[0], 200)
        status, r = self.call('POST', '/api/liberar-soulseek', {})
        self.assertEqual(status, 400)
        self.assertIn('rodada', r['erro'])


class ExcluirPlaylistServerTests(ServerFixture, unittest.TestCase):
    def test_preview_does_not_delete(self):
        status, r = self.call('POST', '/api/excluir-playlist-previa', {'pasta': self.root.name})
        self.assertEqual((status, r['ok']), (200, True))
        self.assertEqual(r['pasta'], self.root.name)
        self.assertTrue(self.root.exists())

    def test_requires_the_typed_word_and_the_files_choice(self):
        for body in ({}, {'confirmacao': 'sim', 'apagar_arquivos': True}, {'confirmacao': 'excluir'}):
            status, r = self.call('POST', '/api/excluir-playlist', dict(body, pasta=self.root.name))
            self.assertEqual(status, 400, body)
            self.assertTrue(self.root.exists())

    def test_deletes_playlist_and_delivered_files(self):
        (self.base / 'Prontas').mkdir(exist_ok=True)
        pronto = self.base / 'Prontas' / 'a.mp3'
        pronto.write_bytes(b'x')
        data = json.loads((self.root / 'progresso.json').read_text())
        next(iter(data['tracks'].values()))['final_path'] = str(pronto)
        (self.root / 'progresso.json').write_text(json.dumps(data))
        status, r = self.call('POST', '/api/excluir-playlist', {'pasta': self.root.name, 'confirmacao': 'excluir',
                                                               'apagar_arquivos': True})
        self.assertEqual((status, r['ok'], r['arquivos_apagados']), (200, True, 1))
        self.assertFalse(self.root.exists() or pronto.exists())
        self.assertEqual(self.call('GET', '/api/estado')[1]['playlists'], [])

    def test_unknown_playlist_is_404(self):
        status, _ = self.call('POST', '/api/excluir-playlist', {'pasta': 'Nada', 'confirmacao': 'excluir',
                                                                 'apagar_arquivos': True})
        self.assertEqual(status, 404)


class AtualizarListaServerTests(ServerFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.sp = self.base / 'Sp'
        (self.sp / 'app').mkdir(parents=True)
        tracks = [{'position': i, 'spotify_id': f'id{i}', 'title': f'F{i}', 'artists_display': 'A', 'artists': [{'name': 'A'}],
                   'duration_ms': 1000} for i in (1, 2)]
        (self.sp / 'playlist.json').write_text(json.dumps({'source': 'spotify', 'playlist_id': '37i9dQZF1DXcBWIGoYBM5M', 'playlist_name': 'Sp',
                                                           'tracks': tracks}))
        (self.sp / 'criterios_busca.json').write_text('{}')
        (self.sp / 'progresso.json').write_text(json.dumps({'tracks': {
            '1': {'position': 1, 'spotify_id': 'id1', 'status': 'completed_verified'},
            '2': {'position': 2, 'spotify_id': 'id2', 'status': 'pending'}}}))

    def fresh_catalog(self, ids):
        tracks = [{'position': i, 'spotify_id': f'id{i}', 'title': f'F{i}', 'artists_display': 'A', 'artists': [{'name': 'A'}],
                   'duration_ms': 1000} for i in ids]
        return {'source': 'spotify', 'playlist_id': '37i9dQZF1DXcBWIGoYBM5M', 'tracks': tracks,
                'expected_count_from_public_playlist': len(tracks), 'truncated_by_embed_limit': False}

    def test_update_adds_new_tracks_and_reports_them(self):
        self.fresh = lambda: (self.fresh_catalog([1, 2, 3]), {})
        status, result = self.call('POST', '/api/atualizar-lista', {'pasta': 'Sp'})
        self.assertEqual((status, result['ok'], result['novas'], result['sairam']), (200, True, 1, 0))
        faixas = self.call('GET', '/api/playlist?pasta=Sp')[1]
        self.assertEqual(len(faixas['faixas']), 3)
        self.assertTrue(faixas['faixas'][2]['nova_na_lista'])
        self.assertTrue(faixas['lista_verificada_em'])

    def test_update_reports_source_errors_and_needs_header(self):
        def broken():
            raise playlist_import.ImportacaoError('A playlist está privada.')
        self.fresh = broken
        status, result = self.call('POST', '/api/atualizar-lista', {'pasta': 'Sp'})
        self.assertEqual(status, 400)
        self.assertIn('privada', result['erro'])
        status, _ = self.call('POST', '/api/atualizar-lista', {'pasta': 'Sp'}, headers={'X-Painel': ''})
        self.assertNotEqual(status, 200)

    def test_atualizar_sempre_procura_no_disco_mesmo_sem_faixa_nova_ou_sem_a_fonte(self):
        achou = {'ativo': True, 'procura': 'Procurei: achei 1.'}
        with mock.patch.object(self.painel, 'conferir_biblioteca', return_value=achou) as conferir:
            self.fresh = lambda: (self.fresh_catalog([1, 2]), {})
            status, result = self.call('POST', '/api/atualizar-lista', {'pasta': 'Sp'})
            self.assertEqual((status, result['novas'], result['biblioteca']), (200, 0, achou))
            def broken():
                raise playlist_import.ImportacaoError('A playlist está privada.')
            self.fresh = broken
            status, result = self.call('POST', '/api/atualizar-lista', {'pasta': 'Sp'})
        self.assertEqual((status, conferir.call_count), (400, 2))
        self.assertIn('privada', result['erro'])
        self.assertIn('achei 1', result['erro'])

    def test_reload_endpoint_brings_back_and_resumes_only_when_asked(self):
        data = json.loads((self.root / 'playlist.json').read_text())
        data.update(playlist_id='PX', source='spotify')
        data['tracks'][0]['excluded'] = True
        (self.root / 'playlist.json').write_text(json.dumps(data))
        (self.root / 'PARAR').write_text('x')
        clean = [{k: v for k, v in t.items() if k != 'excluded'} for t in data['tracks']]
        self.fresh = lambda: ({'playlist_id': 'PX', 'source': 'spotify', 'tracks': clean,
                               'expected_count_from_public_playlist': len(clean)}, {})
        body = {'pasta': 'Minha', 'trazer_excluidas': True, 'versoes_completas': True, 'retomar': False}
        with mock.patch.object(self.painel, 'conferir_biblioteca', return_value={}):
            self.assertEqual(self.painel.action('/api/recarregar-previa', {'pasta': 'Minha'})['excluidas'], ['Artista - Faixa 1'])
            result = self.painel.action('/api/recarregar', body)
            self.assertEqual((result['excluidas_de_volta'], result['curtas']), (1, 0))   # regras antigas: não troca as curtas
            self.assertTrue((self.root / 'PARAR').exists())
            self.painel.action('/api/recarregar', dict(body, retomar=True))
            self.assertFalse((self.root / 'PARAR').exists())
            with self.assertRaises(ValueError):
                self.painel.action('/api/recarregar', {'pasta': 'Minha'})

    def test_offer_can_be_accepted_or_refused_in_the_panel(self):
        def store():
            track = json.loads((self.root / 'playlist.json').read_text())['tracks'][0]
            (self.root / 'versoes.json').write_text(json.dumps({'faixas': {'1': {
                'titulo': track['title'], 'duracao_ms': track['duration_ms'], 'em': NOW, 'resultado': {
                    'status': 'completa', 'segundos': 438, 'confianca': 'media', 'fontes': ['YouTube'], 'titulo': 'v',
                    'link': None, 'titulos': ['v'], 'titulos_catalogo': []}}}}))
        store()
        with mock.patch.object(self.painel, 'conferir_biblioteca', return_value={}):
            self.assertTrue(self.painel.action('/api/versao-completa', {'pasta': 'Minha', 'posicao': 1})['aplicado'])
            row = self.painel.playlist('Minha')['faixas'][0]
            self.assertEqual((row['duracao'], row['versao_trocada']['duracao_curta']), ('7:18', '0:01'))
            self.painel.action('/api/ficar-com-curta', {'pasta': 'Minha', 'posicao': 1})
            row = self.painel.playlist('Minha')['faixas'][0]
            self.assertEqual((row['titulo'], row['versao_trocada'], row['versao_oferta']), ('Faixa 1', None, None))
            with self.assertRaises(ValueError):
                self.painel.action('/api/versao-completa', {'pasta': 'Minha', 'posicao': 2})

    def test_importing_an_existing_playlist_offers_the_update_instead_of_duplicating(self):
        status, result = self.call('POST', '/api/importar', {'link': 'https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M', 'destino': '/x'})
        self.assertEqual((status, result['ok'], result['existente']), (200, False, 'Sp'))
        self.assertEqual(self.imported, [])


class EventosTests(WorkerFixture, ServerFixture, unittest.TestCase):
    def names(self, root):
        return [e['evento'] for e in painel.eventos.read(root)]

    def test_rodada_fica_no_log_com_o_que_o_runner_fez(self):
        root = make_playlist(self.base, 'Roda', ['pending'], authorized=True)
        worker, _ = self.worker(self.base)

        def popen(command, **kwargs):   # um runner qualquer, até de versão antiga: só grava o progresso
            (root / 'progresso.json').write_text(json.dumps({'tracks': {'1': {
                'position': 1, 'spotify_id': 'id1', 'status': 'completed_verified', 'verified_at': time.time()}}}))
            return FakeProcess(command)
        worker.popen = popen
        self.cycle_at(worker, NOW)
        self.assertEqual(sorted(self.names(root)), ['baixada', 'rodada_comecou', 'rodada_terminou'])
        geral = painel.eventos.read(self.base, painel.eventos.SOULSEEK_FILE)
        self.assertEqual([e['evento'] for e in geral], ['soulseek_conectou'])
        self.api.logged = False
        self.cycle_at(worker, NOW + 100)
        self.cycle_at(worker, NOW + 200)
        geral = painel.eventos.read(self.base, painel.eventos.SOULSEEK_FILE)
        self.assertEqual([e['evento'] for e in geral], ['soulseek_conectou', 'soulseek_desconectou'])

    def test_log_e_completado_ao_abrir_e_depois_da_rodada(self):
        root = make_playlist(self.base, 'Roda', ['pending'], authorized=True)
        worker, _ = self.worker(self.base)
        worker.transfers_db = self.base / 'transfers.db'
        with mock.patch.object(painel.recuperar, 'run', side_effect=[{'novos': {'Roda': 1}, 'sem_dono': 0}, OSError('x')]) as run:
            worker.completar_log()
            self.cycle_at(worker, NOW)   # o erro da recuperação não derruba a rodada
        self.assertEqual([c.args[2] for c in run.call_args_list], [None, root])
        self.assertIn('rodada_terminou', self.names(root))

    def test_erro_no_log_nao_para_os_downloads(self):
        make_playlist(self.base, 'Roda', ['pending'], authorized=True)
        worker, runs = self.worker(self.base)
        quebrado = mock.Mock(side_effect=OSError('disco cheio'))
        with mock.patch.multiple(painel.eventos, observe=quebrado, record=quebrado, record_general=quebrado):
            self.cycle_at(worker, NOW)
            self.assertEqual(self.call('POST', '/api/iniciar', {'pasta': 'Minha'})[0], 200)
        self.assertEqual(runs, ['Roda'])

    def test_cliques_entram_no_log_e_o_csv_e_entregue(self):
        for path in ('/api/iniciar', '/api/pausar', '/api/rebuscar'):
            self.assertEqual(self.call('POST', path, {'pasta': 'Minha'})[0], 200)
        self.assertEqual(self.names(self.root)[:3], ['downloads_ligados', 'pausada', 'rebusca_pedida'])
        status, data = self.call('GET', '/api/eventos.csv?pasta=Minha')
        self.assertEqual(status, 200)
        self.assertIn('rebusca_pedida', data.decode('utf-8-sig'))
        self.assertEqual(self.call('GET', '/api/eventos.csv?pasta=../x')[0], 404)


class AnalyticsServerTests(ServerFixture, unittest.TestCase):
    def test_metricas_filtros_e_pagina(self):
        status, data = self.call('GET', '/api/analytics?dias=30')
        self.assertEqual((status, data['agora_na_lista']['faixas'], data['dias']), (200, 2, 30))
        self.assertEqual(self.call('GET', '/api/analytics?pasta=Minha')[1]['dias'], None)
        for bad in ('pasta=../x', 'dias=0', 'dias=abc', 'dias=99999'):
            self.assertEqual(self.call('GET', '/api/analytics?' + bad)[0], 404)
        status, html = self.call('GET', '/analytics')
        self.assertEqual(status, 200)
        self.assertNotIn(b'{{NOME}}', html)
        self.assertNotIn(b'innerHTML', html)   # nome de usuário vem da rede: sempre como texto
        self.assertIn('href="/analytics"', (Path(painel.__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8'))


class CadastroManualServerTests(ServerFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.painel.biblioteca_path = self.base / 'biblioteca.json'
        painel.biblioteca_local.save_config({'ativo': False, 'pastas': []}, self.painel.biblioteca_path)

    def test_create_and_add_without_starting_downloads(self):
        status, result = self.call('POST', '/api/criar-manual', {
            'nome': 'Jimi Jules Nova', 'faixas': 'Jimi Jules - Whisper To Me', 'destino': str(self.base / 'DJ')})
        self.assertEqual((status, result['faixas']), (200, 1))
        status, result = self.call('POST', '/api/adicionar-faixas', {'pasta': 'Jimi Jules Nova', 'faixas': 'A - B 5:00'})
        self.assertEqual((status, result['novas']), (200, 1))
        state = self.call('GET', '/api/playlist?pasta=Jimi%20Jules%20Nova')[1]
        self.assertEqual((state['situacao'], len(state['faixas'])), ('nao_iniciada', 2))

    def test_error_is_shown_to_the_user(self):
        status, result = self.call('POST', '/api/criar-manual', {'nome': 'X', 'faixas': 'errada', 'destino': str(self.base)})
        self.assertEqual(status, 400)
        self.assertIn('Linha 1', result['erro'])


class PaginaTests(unittest.TestCase):
    def test_import_warns_that_nothing_was_downloaded_and_points_to_the_button(self):
        html = (Path(__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        for text in ('id="dlg-iniciar"', 'Nada foi baixado ainda', 'perguntarIniciar(r)', 'falta iniciar os downloads',
                     'ainda não começou a baixar'):
            self.assertIn(text, html)


class BibliotecaValidator:
    """Aceita qualquer arquivo cujo caminho não tenha "192"; os testes do módulo cobrem as regras."""

    def validate(self, path, candidate, track):
        if '192' in str(path):
            raise ValueError('MP3 não é MPEG1 Layer3 CBR320 em todos os frames')
        return {'format': candidate['format']}

    def probe(self, path):
        return {'streams': [{'codec_type': 'audio', 'codec_name': 'mp3', 'bit_rate': '192000'}]}


class BibliotecaServerTests(ServerFixture, unittest.TestCase):
    """Já tenho no computador: importar confere, o painel mostra o caminho e o Finder abre o arquivo."""

    def setUp(self):
        super().setUp()
        self.music = self.base / 'Musicas'
        (self.music / 'Underworld').mkdir(parents=True)
        self.arquivo = self.music / 'Underworld' / 'Underworld - Beautiful Burnout.flac'
        self.arquivo.write_bytes(b'x' * 10)
        (self.music / '192').mkdir()
        (self.music / '192' / 'Massive Attack - Teardrop.mp3').write_bytes(b'x' * 10)
        self.revealed = []
        self.painel.biblioteca_path = self.base / 'biblioteca.json'
        self.painel.biblioteca_validator = BibliotecaValidator()
        self.painel.revealer = self.revealed.append
        painel.biblioteca_local.save_config({'ativo': True, 'pastas': [str(self.music)]}, self.painel.biblioteca_path)
        test = self

        def importer(base, link, destino):
            root = Path(base) / 'Importada'
            (root / 'app').mkdir(parents=True)
            tracks = [{'position': 1, 'spotify_id': 's1', 'title': 'Beautiful Burnout', 'artists': [{'name': 'Underworld'}],
                       'artists_display': 'Underworld', 'duration_ms': 489000},
                      {'position': 2, 'spotify_id': 's2', 'title': 'Teardrop', 'artists': [{'name': 'Massive Attack'}],
                       'artists_display': 'Massive Attack', 'duration_ms': 330000},
                      {'position': 3, 'spotify_id': 's3', 'title': 'Nada Igual', 'artists': [{'name': 'Ninguém'}],
                       'artists_display': 'Ninguém', 'duration_ms': 200000}]
            (root / 'playlist.json').write_text(json.dumps({'playlist_name': 'Importada', 'tracks': tracks}))
            (root / 'criterios_busca.json').write_text(json.dumps({'output_dir': str(Path(base) / 'Entrega')}))
            test.imported.append(link)
            return {'pasta': 'Importada', 'faixas': 3}
        self.painel.importer = importer

    def test_import_checks_the_computer_and_the_panel_shows_the_path(self):
        status, result = self.call('POST', '/api/importar', {'link': 'L', 'destino': str(self.base)})
        self.assertEqual(status, 200)
        b = result['biblioteca']
        self.assertEqual((b['ja_tenho'], b['qualidade_menor'], b['conferidas']), (1, 1, 3))
        self.assertEqual(b['mensagem'], '1 faixa já está no seu computador e não será baixada; 1 está no computador só em qualidade menor e será baixada.')
        faixas = {f['posicao']: f for f in self.call('GET', '/api/playlist?pasta=Importada')[1]['faixas']}
        self.assertEqual((faixas[1]['grupo'], faixas[1]['rotulo']), ('ja_tenho', 'Já tenho no computador'))
        self.assertEqual((faixas[1]['arquivo_local'], faixas[1]['formato_local']), (str(self.arquivo), 'FLAC'))
        self.assertEqual(faixas[2]['grupo'], 'procurando')
        self.assertEqual(faixas[2]['qualidade_menor_local']['motivo'], 'MP3 192 kbps')
        self.assertIsNone(faixas[3]['arquivo_local'])
        state = self.call('GET', '/api/playlist?pasta=Importada')[1]
        self.assertEqual((state['indicadores']['ja_tenho'], state['biblioteca_conferida']['ja_tenho']), (1, 1))
        self.assertTrue(painel_estado.has_work(self.base / 'Importada'))   # as outras duas ainda vão ser buscadas

    def test_reveal_only_the_recorded_file_and_download_anyway(self):
        self.call('POST', '/api/importar', {'link': 'L', 'destino': str(self.base)})
        self.assertEqual(self.call('POST', '/api/mostrar-arquivo', {'pasta': 'Importada', 'posicao': 1})[0], 200)
        self.assertEqual(self.revealed, [self.arquivo])
        self.assertEqual(self.call('POST', '/api/mostrar-arquivo', {'pasta': 'Importada', 'posicao': 3})[0], 404)
        self.assertEqual(self.call('POST', '/api/mostrar-arquivo', {'pasta': 'Importada', 'posicao': '/etc/passwd'})[0], 400)
        self.assertEqual(self.call('POST', '/api/baixar-mesmo-assim', {'pasta': 'Importada', 'posicao': 1})[0], 200)
        faixa = self.call('GET', '/api/playlist?pasta=Importada')[1]['faixas'][0]
        self.assertEqual((faixa['grupo'], faixa['arquivo_local'], faixa['baixar_mesmo_assim']), ('procurando', None, True))
        status, result = self.call('POST', '/api/conferir-biblioteca', {'pasta': 'Importada'})
        self.assertEqual((status, result['ja_tenho']), (200, 0))   # não volta a marcar

    def test_manual_check_finds_files_added_later(self):
        self.call('POST', '/api/importar', {'link': 'L', 'destino': str(self.base)})
        (self.music / 'Ninguém - Nada Igual.wav').write_bytes(b'x' * 10)
        status, result = self.call('POST', '/api/conferir-biblioteca', {'pasta': 'Importada'})
        self.assertEqual((status, result['ja_tenho']), (200, 2))   # a 1 é reconferida e continua lá

    def test_folders_can_be_added_removed_and_the_check_turned_off(self):
        extra = self.base / 'HD Externo'
        extra.mkdir()
        status, result = self.call('POST', '/api/biblioteca', {'acao': 'adicionar', 'caminho': str(extra)})
        self.assertEqual((status, result['pastas']), (200, [str(self.music), str(extra)]))
        self.assertEqual(self.call('POST', '/api/biblioteca', {'acao': 'adicionar', 'caminho': 'relativa'})[0], 400)
        self.assertEqual(self.call('POST', '/api/biblioteca', {'acao': 'remover', 'caminho': str(extra)})[1]['pastas'], [str(self.music)])
        self.call('POST', '/api/biblioteca', {'acao': 'ativo', 'ativo': False})
        self.assertFalse(self.call('GET', '/api/estado')[1]['biblioteca']['ativo'])
        status, result = self.call('POST', '/api/importar', {'link': 'L', 'destino': str(self.base)})
        self.assertEqual(result['biblioteca'], {'ativo': False, 'conferidas': 0, 'ja_tenho': 0, 'qualidade_menor': 0,
                                                'voltaram_para_busca': 0, 'mensagem': '', 'procura': painel.biblioteca_local.describe_search({'ativo': False})})

    def test_folder_picker_for_the_library_has_its_own_prompt(self):
        asked = []
        self.painel.chooser = lambda initial, **kw: asked.append(kw) or '/Users/x/Musicas'
        self.assertEqual(self.call('POST', '/api/escolher-pasta', {'para': 'biblioteca'})[1]['caminho'], '/Users/x/Musicas')
        self.assertEqual(asked, [{'prompt': 'Escolha uma pasta com as suas músicas'}])

    def test_page_has_the_library_dialog_filter_and_buttons(self):
        html = (Path(__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        for text in ('id="dlg-biblioteca"', "'Já no computador'", 'Mostrar no Finder', 'Copiar caminho', 'Baixar mesmo assim',
                     'Conferir no computador', '/api/mostrar-arquivo', '/api/baixar-mesmo-assim', '/api/conferir-biblioteca'):
            self.assertIn(text, html)


class AjudaTests(ServerFixture, unittest.TestCase):
    def get(self, path):
        conn = HTTPConnection('127.0.0.1', self.painel.port, timeout=5)
        conn.request('GET', path, headers={'Host': f'127.0.0.1:{self.painel.port}'})
        res = conn.getresponse()
        return res.status, res.read().decode('utf-8')

    def test_guide_is_served_with_the_product_name_everywhere(self):
        for path in ('/ajuda', '/'):
            status, html = self.get(path)
            self.assertEqual(status, 200)
            self.assertNotIn('{{NOME}}', html)
            self.assertIn(painel.NOME_APP, html)
        status, html = self.get('/ajuda')
        for section in ('visao', 'passos', 'spotify', 'youtube', 'catalogos', 'formatos', 'estados', 'soulseek', 'duvidas'):
            self.assertIn(f'id="{section}"', html)
            self.assertIn(f'href="#{section}"', html)

    def test_panel_has_the_help_button_overlay_and_first_time_card(self):
        html = (Path(__file__).parent / 'painel' / 'index.html').read_text(encoding='utf-8')
        for text in ('id="ajuda-abrir"', 'id="dlg-ajuda"', '← Voltar ao painel', "history.pushState({ ajuda: true }", "'popstate'",
                     'Primeira vez aqui?', 'data-ajuda="catalogos"'):
            self.assertIn(text, html)

    def test_numbers_in_the_guide_match_the_code(self):
        import youtube_import
        import retry_policy
        import runner
        here = Path(__file__).resolve().parent   # no repositório o modelo fica em ../templates; instalado, em tools/templates
        template_file = next(f for f in (here / 'templates' / 'criterios_busca.json', here.parent / 'templates' / 'criterios_busca.json') if f.is_file())
        template = json.loads(template_file.read_text())
        html = painel.render_page(painel.AJUDA).decode('utf-8')
        self.assertIn(f'{youtube_import.PAGE_LIMIT} primeiras', html)
        self.assertIn(f'{youtube_import.PAGE_LIMIT} primeiros', html)
        self.assertIn(f'{youtube_import.UPLOAD_TOLERANCE_MS // 1000} s', html)
        self.assertIn(f'{youtube_import.TOPIC_TOLERANCE_MS // 1000} s', html)
        self.assertIn(f'{youtube_import.LONG_VIDEO_MS // 60000} min', html)
        self.assertIn(f'{template["trocar_fila_parada_minutos"]} minutos', html)
        self.assertIn(f'{runner.STALLED_USER_SECONDS // 3600} horas', html)
        self.assertIn(f'{retry_policy.WINDOW_SECONDS // 86400} dias', html)
        self.assertIn('30 min, 1 h, 2 h, 4 h e depois a cada 6 h', html)
        self.assertEqual([s // 60 for s in retry_policy.SCHEDULE_SECONDS], [30, 60, 120, 240, 360])
