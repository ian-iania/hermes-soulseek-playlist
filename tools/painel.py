#!/usr/bin/env python3
"""Painel local do Soulseek-Playlist (http://127.0.0.1:5031).

Mostra o progresso de cada playlist, importa playlists pelo link do Spotify ou
do YouTube, edita e exclui faixas, abre o seletor de pasta do macOS e mantém um
worker que roda o runner e as re-buscas. Só escuta em 127.0.0.1 e só aceita o
próprio endereço como Host.
"""

import argparse
import datetime
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
APP_DIR = None   # código instalado do app (copiado para as playlists novas ou atualizadas)
for candidate in (HERE / 'canonical-app', HERE.parent / 'app'):
    if (candidate / 'runner.py').is_file():
        sys.path.insert(0, str(candidate))
        APP_DIR = candidate
        break

import analytics  # noqa: E402
import atualizar_lista  # noqa: E402
import biblioteca_local  # noqa: E402
import atualizar_regras  # noqa: E402
import compartilhamento  # noqa: E402
import edicoes  # noqa: E402
import eventos  # noqa: E402
import excluir_playlist  # noqa: E402
import manual_import  # noqa: E402
import nomes_alternativos  # noqa: E402
import painel_estado  # noqa: E402
import palpites  # noqa: E402
import playlist_import  # noqa: E402
import recarregar  # noqa: E402
import reconexao  # noqa: E402
import recuperar  # noqa: E402
import retry_policy  # noqa: E402
import slskd_conta  # noqa: E402
import runner  # noqa: E402
import versao_completa  # noqa: E402

PORT = 5031
MIN_GAP_SECONDS = 30          # intervalo mínimo entre duas execuções da mesma playlist
SLSKD_CHECK_SECONDS = 20
EVENT_SECONDS = 2             # de quanto em quanto tempo o log olha o progresso durante uma rodada
MAX_BODY = 64 * 1024
INDEX = HERE / 'painel' / 'index.html'
AJUDA = HERE / 'painel' / 'ajuda.html'
ANALYTICS = HERE / 'painel' / 'analytics.html'
# Nome mostrado ao usuário (título, cabeçalho, guia). Trocar aqui muda tudo; as pastas e o instalador não dependem dele.
NOME_APP = 'Garimpo Digital'


def render_page(path):
    return path.read_text(encoding='utf-8').replace('{{NOME}}', NOME_APP).encode('utf-8')
# Ícones das fontes: opcionais. Quem quiser os ícones oficiais coloca os arquivos
# (baixados das páginas de marca do Spotify e do YouTube) em painel/fontes/.
FONTES = HERE / 'painel' / 'fontes'
FONTE_ARQUIVOS = {f'{name}.{ext}': mime for name in ('spotify', 'youtube')
                  for ext, mime in (('svg', 'image/svg+xml'), ('png', 'image/png'))}


def now():
    return time.time()


def log(message):
    stamp = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    print(f'{stamp} {message}', file=sys.stderr, flush=True)


def registrar(function, *args, **data):
    """Grava no log de eventos. O log é um extra: nenhum erro nele pode parar o app."""
    try:
        return function(*args, **data)
    except Exception as exc:
        log(f'log de eventos: {type(exc).__name__}: {exc}')
        return None


def playlists(base):
    base = Path(base)
    if not base.is_dir():
        return []
    return sorted((path for path in base.iterdir()
                   if path.is_dir() and not path.name.startswith('.') and painel_estado.is_playlist(path)),
                  key=lambda path: path.name.casefold())


def is_active(root):
    criteria = json.loads((Path(root) / 'criterios_busca.json').read_text(encoding='utf-8'))
    return (criteria.get('automatic_download_enabled') is True and criteria.get('user_authorized_downloads') is True
            and not (Path(root) / 'PARAR').exists())


class Worker(threading.Thread):
    """Roda, uma playlist por vez, as re-buscas devidas e o runner com --download."""

    def __init__(self, base, interval=10, api_factory=None, popen=subprocess.Popen, python=sys.executable,
                 conta=None, shares_config=None, transfers_db=None):
        super().__init__(daemon=True, name='worker')
        self.base, self.interval, self.popen, self.python = Path(base), interval, popen, python
        self.conta = conta or slskd_conta
        self.reconexao = reconexao.Reconexao()
        self.api_factory = api_factory or runner.make_local_api
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.current, self.process, self.last_cycle, self.last_error = None, None, None, None
        self.last_run, self._api = {}, None
        self.slskd = {'online': False, 'logado': False, 'verificado_em': None}
        self.logado_no_log = None
        self.liberado = False   # o usuário soltou a conta Soulseek de propósito (slskd desligado)
        self.shares_config = shares_config   # slskd.yml onde gravar as pastas compartilhadas (None: não mexe)
        self.transfers_db = transfers_db     # histórico de downloads do slskd (None: não completa o log)
        self.compartilhar_pendente = False
        self.senha_recusada = False      # o Soulseek rejeitou a senha salva: não adianta tentar de novo
        self.senha_restaurada = False    # já tentou a cópia do Keychain nesta rodada
        self.conferir = None             # confere faixas no computador (definido pelo Painel)
        self.compartilhar_conferir_em = None   # depois de reiniciar, confere se o slskd subiu

    def api(self):
        if self._api is None:
            try:
                self._api = self.api_factory()
            except (OSError, ValueError):
                return None
        return self._api

    def refresh_slskd(self, force=False):
        if not force and self.slskd['verificado_em'] and now() - self.slskd['verificado_em'] < SLSKD_CHECK_SECONDS:
            return self.slskd
        api = self.api()
        state = {'online': False, 'logado': False, 'verificado_em': now()}
        if api is not None:
            try:
                application = api.request('GET', 'application') or {}
                state.update(online=True, logado=bool((application.get('server') or {}).get('isLoggedIn')))
            except runner.ApiError:
                self._api = None  # a chave pode ter mudado; relê na próxima vez
        if state['online'] and self.liberado:
            self.liberado = False   # alguém religou o slskd (por exemplo, abrindo o app): voltou a usar a conta
        if state['logado'] != self.logado_no_log:   # só as mudanças; a primeira leitura também conta
            self.logado_no_log = state['logado']
            registrar(eventos.record_general, self.base,
                      'soulseek_conectou' if state['logado'] else 'soulseek_desconectou',
                      motivo=None if state['logado'] else 'liberado_pelo_usuario' if self.liberado
                      else 'sem_login' if state['online'] else 'slskd_fora_do_ar')
        self.slskd = state
        return state

    def liberar(self):
        """Desliga o slskd para a conta poder ser usada em outro programa Soulseek."""
        if self.process is not None:
            raise ValueError('Há uma rodada de downloads em andamento. Clique em Pausar nas playlists, espere '
                             'alguns segundos e tente de novo.')
        self.conta.stop()
        self.liberado = True
        self._api = None
        self.slskd = {'online': False, 'logado': False, 'verificado_em': now()}
        self.wake.set()

    def completar_log(self, only=None):
        """Põe no log os horários exatos que o slskd gravou: o passado ao abrir, e cada rodada quando ela acaba."""
        if self.transfers_db is None:
            return
        roots = playlists(self.base)
        if only is None:
            for root in roots:
                registrar(eventos.observe, root)   # as buscas antigas entram antes: a recuperação as usa
        result = registrar(recuperar.run, roots, self.transfers_db, only)
        if result and only is None and any(result['novos'].values()):
            log(f"log de eventos: {sum(result['novos'].values())} evento(s) recuperado(s) do slskd")

    def run(self):
        self.completar_log()
        while not self.stopping.is_set():
            try:
                self.cycle()
            except Exception as exc:  # o worker não pode morrer por uma playlist
                self.last_error = type(exc).__name__ + ': ' + str(exc)
                log('worker: ' + self.last_error)
            self.last_cycle = now()
            self.wake.wait(self.interval)
            self.wake.clear()

    def sincronizar_compartilhamento(self):
        """Põe a pasta de entrega de cada playlist em shares do slskd e reinicia o slskd uma vez, se mudou."""
        if self.shares_config is None:
            return
        if self.compartilhar_conferir_em is not None and now() >= self.compartilhar_conferir_em:
            self.compartilhar_conferir_em = None
            if not self.slskd.get('online') and not self.liberado:
                # o slskd não subiu com as pastas novas (configuração recusada): desliga o compartilhamento do app
                compartilhamento.definir(self.base, False)
                log('compartilhamento: slskd não subiu com as pastas novas; compartilhamento do app desligado')
        try:
            if compartilhamento.sincronizar(self.base, playlists(self.base), config=self.shares_config):
                self.compartilhar_pendente = True
                log('compartilhamento: pastas das playlists adicionadas ao slskd.yml')
        except (OSError, slskd_conta.ContaError) as exc:
            log(f'compartilhamento: {type(exc).__name__}')
            return
        if not self.compartilhar_pendente:
            return
        if self.process is not None or self.liberado or not self.slskd.get('online'):
            return   # o slskd lê a lista quando subir; se estiver rodando, reinicia assim que der
        try:
            self.conta.restart()
            self._api = None
            self.compartilhar_pendente = False
            self.compartilhar_conferir_em = now() + 90
            self.slskd['verificado_em'] = None
            log('compartilhamento: slskd reiniciado para compartilhar as pastas')
        except Exception as exc:
            log(f'compartilhamento: reinício falhou: {type(exc).__name__}')

    def cycle(self):
        slskd = self.refresh_slskd()
        self.sincronizar_compartilhamento()
        self.reconectar_se_preciso(slskd)
        for root in playlists(self.base):
            if self.stopping.is_set():
                return
            try:  # edições/exclusões pedidas no painel, em qualquer playlist
                applied = edicoes.apply(root, api=self.api() if slskd['online'] else None)
                if applied['aplicados'] or applied['recusados']:
                    log(f'{root.name}: edições aplicadas {applied["aplicados"]}, recusadas {applied["recusados"]}')
                swapped = [item['position'] for item in applied['aplicados'] if item['op'] == 'versao_completa']
                if swapped and self.conferir:   # a versão completa já está no computador?
                    self.conferir(root, swapped)
            except RuntimeError:
                pass  # runner ativo: ele encerra a rodada ao ver o pedido
            try:  # versão completa entregue: a curta vai para a Lixeira
                for item in versao_completa.finish(root):
                    log(f'{root.name}: versão completa da faixa {item["position"]} pronta; '
                        + (f'curta não foi para a Lixeira: {item["erro"]}' if item['erro'] else 'curta na Lixeira'))
                    registrar(eventos.record, root, 'curta_para_lixeira', posicao=item['position'],
                              detalhes={'arquivos': item['arquivos'], 'erro': item['erro']})
            except RuntimeError:
                pass
            except Exception as exc:
                log(f'{root.name}: versão completa: {type(exc).__name__}: {exc}')
            try:  # palpite dos catálogos para vídeos do YouTube em "Revisar" (poucas faixas por ciclo)
                palpites.update(root)
            except Exception as exc:
                log(f'{root.name}: palpites: {type(exc).__name__}')
            registrar(eventos.observe, root)
            if not is_active(root):
                continue
            try:
                result = retry_policy.apply(root, api=self.api() if slskd['online'] else None)
                if result['reset']:
                    log(f'{root.name}: {len(result["reset"])} faixa(s) voltaram para a busca')
            except RuntimeError:
                continue  # outro runner (manual?) está ativo nesta playlist
            if not slskd['logado'] or not painel_estado.has_work(root):
                continue
            if now() - self.last_run.get(root.name, 0) < MIN_GAP_SECONDS:
                continue
            self.run_runner(root)

    def reconectar_se_preciso(self, slskd):
        """Conta configurada, conta caída e música para buscar: pede a reconexão sozinho."""
        if self.liberado:
            return  # liberado de propósito
        agora = now()
        if self.reconexao.em_espera(agora):
            return  # disjuntor: slskd desligado de propósito até o fim da espera
        if self.reconexao.espera_terminou(agora):
            try:
                self.conta.restart()   # uma tentativa só ao fim da espera
                log('Soulseek: fim da espera, slskd religado para uma tentativa')
            except Exception as exc:
                log(f'religar o slskd falhou: {type(exc).__name__}')
            self.reconexao.depois_da_espera(agora)
            self._api = None
            self.slskd['verificado_em'] = None
            return
        if not slskd['online']:
            return  # slskd fora do ar: quem o liga é o app Garimpo Digital
        self.reconexao.observar(slskd['logado'], now())
        if slskd['logado']:
            self.senha_recusada = self.senha_restaurada = False
            return
        if not self.conta.current_username():
            return
        if self.verificar_senha():
            return   # senha recusada: o painel pede a senha certa; reconectar com ela só repetiria o erro
        if self.reconexao.deve_desligar(agora):
            try:
                espera = self.reconexao.iniciar_espera(agora)
                self.conta.stop()
                self._api = None
                self.slskd = {'online': False, 'logado': False, 'verificado_em': agora}
                log(f'Soulseek fora por mais de 10 min: slskd desligado por {espera // 60} min para não insistir no servidor')
            except Exception as exc:
                log(f'desligar o slskd falhou: {type(exc).__name__}')
            return
        if not any(is_active(root) and painel_estado.has_work(root) for root in playlists(self.base)):
            return
        acao = self.reconexao.acao(now())
        if acao is None:
            return
        try:
            self.conta.restart()  # o slskd sobe de novo e entra com a conta gravada no slskd.yml
            self._api = None
            log(f'Soulseek desconectado: reconexão automática (tentativa {self.reconexao.tentativas})')
        except Exception as exc:  # a próxima tentativa vem no tempo do plano
            log(f'reconexão automática falhou: {type(exc).__name__}')
        self.slskd['verificado_em'] = None  # confere o resultado no próximo ciclo

    def verificar_senha(self):
        """True se o Soulseek recusou a senha salva. Antes de desistir, tenta uma vez a cópia do Keychain."""
        if self.shares_config is None:
            return False
        if slskd_conta.login_result(self.shares_config)[0] != 'recusada':
            self.senha_recusada = False
            return False
        if not self.senha_restaurada:
            self.senha_restaurada = True
            try:
                backup = slskd_conta.restore_from_keychain(self.shares_config)
                if backup:
                    slskd_conta.write_account(backup[0], backup[1], self.shares_config)
                    self.conta.restart()
                    self._api = None
                    self.slskd['verificado_em'] = None
                    log('Soulseek recusou a senha salva: voltei à cópia do Keychain e reconectei')
                    return True
            except Exception as exc:
                log(f'cópia do Keychain não aplicada: {type(exc).__name__}')
        if not self.senha_recusada:
            log('Soulseek recusou a senha salva: parei de reconectar até a senha ser corrigida no painel')
        self.senha_recusada = True
        return True

    def run_runner(self, root):
        operations = root / 'operations'
        operations.mkdir(mode=0o700, exist_ok=True)
        log_path = operations / ('painel-runner-' + datetime.date.today().strftime('%Y%m%d') + '.log')
        command = [self.python, str(root / 'app' / 'runner.py'), '--root', str(root), '--download']
        self.current = root.name
        registrar(eventos.observe, root)   # o que mudou antes da rodada (rebusca, edição) entra antes dela
        registrar(eventos.record, root, 'rodada_comecou')
        started, code, finished = now(), None, threading.Event()

        def watch():
            while not finished.wait(EVENT_SECONDS):
                registrar(eventos.observe, root)
        watcher = threading.Thread(target=watch, daemon=True, name='eventos')
        watcher.start()
        try:
            with log_path.open('a', encoding='utf-8') as stream:
                stream.write(f'\n== {datetime.datetime.now().astimezone().isoformat(timespec="seconds")}\n')
                stream.flush()
                self.process = self.popen(command, cwd=str(root), stdout=stream, stderr=subprocess.STDOUT)
                code = self.process.wait()
            if code != 0:
                self.last_error = f'{root.name}: runner terminou com código {code} (veja {log_path.name})'
                log(self.last_error)
        finally:
            finished.set()
            watcher.join()
            registrar(eventos.observe, root)
            registrar(eventos.record, root, 'rodada_terminou', duracao_s=round(now() - started, 1),
                      detalhes={'codigo': code})
            self.completar_log(root)
            self.process, self.current = None, None
            self.last_run[root.name] = now()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()  # o runner trata SIGTERM e grava o estado antes de sair


class Identificador(threading.Thread):
    """Confere nos catálogos se as faixas curtas têm versão completa, sem parar os downloads.

    Separado do Worker porque ele fica ocupado durante uma rodada, e a Apple aceita só ~20 pedidos por minuto."""

    def __init__(self, base, worker=None, interval=10):
        super().__init__(daemon=True, name='identificador')
        self.base, self.worker, self.interval = Path(base), worker, interval
        self.wake, self.stopping = threading.Event(), threading.Event()

    def run(self):
        while not self.stopping.is_set():
            self.cycle()
            self.wake.wait(self.interval)
            self.wake.clear()

    def cycle(self):
        for root in playlists(self.base):
            try:
                if not versao_completa.load(root).get('trabalho'):
                    continue
                while not self.stopping.is_set() and versao_completa.step(root):
                    pass
                if self.worker:
                    self.worker.wake.set()   # aplica as trocas pedidas
            except Exception as exc:
                log(f'{root.name}: conferência das durações: {type(exc).__name__}: {exc}')

    def stop(self):
        self.stopping.set()
        self.wake.set()


def choose_folder(initial=None, run=subprocess.run, prompt='Escolha onde salvar as faixas prontas'):
    """Seletor de pasta nativo do macOS (tem o botão Nova Pasta). None se cancelado."""
    prompt = prompt.replace('"', "'")
    # Dentro do System Events o diálogo abre na frente do navegador (sem isso ele pode ficar escondido atrás).
    script = ['-e', 'tell application "System Events"', '-e', 'activate']
    if initial and Path(initial).is_dir():
        quoted = '"' + str(initial).replace('\\', '\\\\').replace('"', '\\"') + '"'
        script += ['-e', f'POSIX path of (choose folder with prompt "{prompt}" '
                         f'default location (POSIX file {quoted}))']
    else:
        script += ['-e', f'POSIX path of (choose folder with prompt "{prompt}")']
    script += ['-e', 'end tell']
    try:
        result = run(['osascript'] + script, capture_output=True, text=True, timeout=900)
    except OSError:
        raise RuntimeError('O seletor de pasta só existe no macOS.') from None
    if result.returncode != 0:
        if '-128' in (result.stderr or ''):
            return None
        raise RuntimeError('O seletor de pasta não abriu: ' + (result.stderr or '').strip()[:200])
    return result.stdout.strip().rstrip('/') or None


def reveal_in_finder(path, run=subprocess.run):
    """Abre o Finder com o arquivo selecionado (não abre nem toca o arquivo)."""
    run(['open', '-R', str(path)], check=False)


class Painel:
    def __init__(self, base, worker, port=PORT, chooser=choose_folder, opener=None, importer=None, conta=None,
                 catalogos_path=None, catalogos_opener=None, lista_fetch=None, shares_config=None,
                 biblioteca_path=None, biblioteca_validator=None, revealer=reveal_in_finder):
        self.base, self.worker, self.port = Path(base).expanduser(), worker, port
        self.biblioteca_path, self.biblioteca_validator, self.revealer = biblioteca_path, biblioteca_validator, revealer
        self.identificador = None   # criado no main; sem ele, o pedido fica guardado no versoes.json
        if worker is not None:
            worker.conferir = self.conferir_biblioteca
        self.shares_config = shares_config
        self.lista_fetch = lista_fetch   # leitura da playlist na fonte (os testes trocam por uma falsa)
        self.catalogos_path, self.catalogos_opener = catalogos_path, catalogos_opener
        self.chooser, self.importer = chooser, importer or playlist_import.create_project
        self.conta = conta or slskd_conta
        self.opener = opener or (lambda path: subprocess.run(['open', str(path)], check=False))

    def root(self, pasta):
        name = str(pasta or '')
        root = self.base / name
        if not name or name != Path(name).name or name.startswith('.') or not painel_estado.is_playlist(root):
            raise LookupError('Playlist não encontrada')
        return root

    def estado(self):
        current = self.worker.current if self.worker else None
        summaries = []
        for root in playlists(self.base):
            state = painel_estado.playlist_state(root, now(), worker=current)
            state.pop('faixas')
            summaries.append(state)
        slskd = dict(self.worker.refresh_slskd() if self.worker else {'online': False, 'logado': False})
        slskd['usuario'] = self.conta.current_username()
        slskd['reconexao'] = self.worker.reconexao.resumo(now()) if self.worker else None
        slskd['liberado'] = bool(self.worker and self.worker.liberado)
        slskd['senha_recusada'] = bool(self.worker and self.worker.senha_recusada)
        icones = {}
        for name in sorted(FONTE_ARQUIVOS):
            if (FONTES / name).is_file():
                icones.setdefault(name.rsplit('.', 1)[0], name)
        config = nomes_alternativos.load_config(self.catalogos_path)
        catalogos = {'discogs': bool(config['discogs_token']), 'discogs_usuario': config.get('discogs_usuario')}
        return {'base': str(self.base), 'destino_padrao': self.destino_padrao(), 'slskd': slskd,
                'compartilhamento': self.compartilhamento(), 'playlists': summaries, 'agora': now(), 'icones_fonte': icones,
                'catalogos': catalogos, 'biblioteca': self.biblioteca(),
                'worker': {'atual': current, 'ultimo_ciclo': self.worker.last_cycle if self.worker else None,
                           'ultimo_erro': self.worker.last_error if self.worker else None}}

    def biblioteca(self):
        """Pastas conferidas para "já tenho no computador"."""
        config = biblioteca_local.load_config(self.biblioteca_path)
        return {'ativo': config['ativo'], 'pastas': config['pastas'],
                'pastas_ausentes': biblioteca_local.missing_folders(config),
                'pastas_playlists': biblioteca_local.playlist_folders(self.base)}

    def conferir_biblioteca(self, root, positions=None):
        """Confere a playlist com o computador. Nunca derruba a importação: em caso de erro, devolve o erro."""
        try:
            result = biblioteca_local.check(root, base=self.base, config_path=self.biblioteca_path,
                                            validator=self.biblioteca_validator, positions=positions)
        except RuntimeError:
            return {'ativo': True, 'erro': 'A playlist está numa rodada de downloads agora; confira de novo daqui a pouco.'}
        except Exception as exc:
            log(f'{Path(root).name}: conferir no computador falhou: {type(exc).__name__}: {exc}')
            return {'ativo': True, 'erro': 'Não consegui conferir o computador (' + type(exc).__name__ + ').'}
        result['mensagem'] = biblioteca_local.describe(result)
        result['procura'] = biblioteca_local.describe_search(result)
        if result['ja_tenho'] or result['voltaram_para_busca'] or result['qualidade_menor']:
            log(f"{Path(root).name}: no computador {result['ja_tenho']}, qualidade menor {result['qualidade_menor']}, "
                f"voltaram {result['voltaram_para_busca']} ({result['arquivos_no_computador']} arquivos vistos)")
        return result

    def conferir_duracoes(self, root):
        """Pede a conferência das faixas curtas nos catálogos. Nunca derruba a importação."""
        try:
            total = versao_completa.start(root)
        except Exception as exc:
            log(f'{Path(root).name}: conferir durações: {type(exc).__name__}: {exc}')
            return 0
        if total and self.identificador:
            self.identificador.wake.set()
        return total

    def recarregar(self, root, body):
        for key in ('trazer_excluidas', 'versoes_completas', 'retomar'):
            if not isinstance(body.get(key), bool):
                raise ValueError(f'Informe {key}: true ou false.')
        result = recarregar.run(root, APP_DIR, fetch=self.lista_fetch, api=self.worker.api() if self.worker else None,
                                restore_excluded=body['trazer_excluidas'])
        registrar(eventos.record, root, 'playlist_recarregada', detalhes={key: result.get(key) for key in (
            'novas', 'sairam', 'voltaram', 'excluidas_de_volta', 'apagadas_de_volta', 'rebuscadas')})
        result['biblioteca'] = self.conferir_biblioteca(root)   # quem já existe não é buscado
        result['curtas'] = self.conferir_duracoes(root) if body['versoes_completas'] and result['regras_novas'] else 0
        if body['retomar'] and (root / 'PARAR').exists():   # só desfaz a pausa; nunca liga uma playlist não iniciada
            (root / 'PARAR').unlink()
            registrar(eventos.record, root, 'downloads_ligados')
        if self.worker:
            self.worker.wake.set()
        result['situacao'] = painel_estado.playlist_state(root, now())['situacao']
        return dict(result, ok=True)

    def compartilhamento(self):
        resumo = {'ativo': compartilhamento.carregar(self.base)['ativo'], 'pastas': []}
        if self.shares_config is not None:
            resumo['pastas'] = slskd_conta.read_shares(self.shares_config)
        return resumo

    def destino_padrao(self):
        """Pasta sugerida para novas playlists: a mesma pasta-mãe das que já existem (a mais recente);
        sem nenhuma no padrão novo, ~/Music/Garimpo Digital."""
        found = []
        for root in playlists(self.base):
            try:
                criteria = json.loads((root / 'criterios_busca.json').read_text(encoding='utf-8'))
                output = Path(str(criteria.get('output_dir') or ''))
                if output.is_absolute() and output.name == root.name:   # padrão novo: <destino>/<nome da playlist>
                    found.append((root.stat().st_mtime, str(output.parent)))
            except (OSError, ValueError):
                continue
        return max(found)[1] if found else str(Path.home() / 'Music' / 'Garimpo Digital')

    def playlist(self, pasta):
        current = self.worker.current if self.worker else None
        return painel_estado.playlist_state(self.root(pasta), now(), worker=current)

    def ouvir(self, pasta, posicao):
        """Só lê uma faixa já disponível na playlist. O cliente não envia caminhos."""
        lista = self.playlist(pasta)
        faixa = next((f for f in lista['faixas'] if f['posicao'] == posicao), None)
        if not faixa:
            raise LookupError('Faixa não encontrada')
        if faixa.get('arquivo_local'):
            arquivo = Path(faixa['arquivo_local'])
        elif faixa['grupo'] == 'pronta' and faixa.get('arquivo'):
            pasta_saida = Path(lista['destino']).resolve()
            arquivo = pasta_saida / faixa['arquivo']
            if arquivo.resolve().parent != pasta_saida:
                raise LookupError('Arquivo fora da pasta de entrega')
        else:
            raise LookupError('Faixa indisponível')
        tipos = {'.mp3': 'audio/mpeg', '.flac': 'audio/flac', '.wav': 'audio/wav',
                 '.m4a': 'audio/mp4', '.aif': 'audio/aiff', '.aiff': 'audio/aiff',
                 '.ogg': 'audio/ogg', '.opus': 'audio/ogg'}
        tipo = tipos.get(arquivo.suffix.lower())
        if not tipo or arquivo.is_symlink() or not arquivo.is_file():
            raise LookupError('Áudio indisponível')
        limite = 96 * 1024 * 1024
        if arquivo.stat().st_size > limite:
            raise ValueError('Prévia limitada a 96 MiB')
        with arquivo.open('rb') as origem:
            dados = origem.read(limite + 1)
        if len(dados) > limite:
            raise ValueError('Prévia limitada a 96 MiB')
        return dados, tipo

    def analytics(self, pasta=None, dias=None):
        """Métricas de uma playlist ou de todas. dias: 1 a 3650; vazio = desde o começo."""
        if dias and not (str(dias).isascii() and str(dias).isdigit() and 1 <= int(dias) <= 3650):
            raise LookupError('Período inválido')
        roots = [self.root(pasta)] if pasta else playlists(self.base)
        for root in roots:
            registrar(eventos.observe, root)
        return analytics.compute(self.base, roots, now(), int(dias) if dias else None)

    def _slskd_mudou(self):
        if self.worker:
            self.worker.liberado = False
            self.worker.senha_recusada = self.worker.senha_restaurada = False
            self.worker.reconexao.reset(now())  # o usuário agiu: recomeça o plano e desfaz a pausa
            self.worker._api = None
            self.worker.slskd['verificado_em'] = None  # reconsulta já no próximo pedido
            self.worker.wake.set()

    def _importada(self, result):
        """Fim comum de toda playlist nova: registra, confere o computador e avisa o worker."""
        pasta = result.get('pasta') if isinstance(result, dict) else None
        if pasta and painel_estado.is_playlist(self.base / pasta):   # já tenho alguma no computador?
            registrar(eventos.imported, self.base / pasta, detalhes={'faixas': result.get('faixas')})
            result['biblioteca'] = self.conferir_biblioteca(self.base / pasta)
            result['curtas'] = self.conferir_duracoes(self.base / pasta)
        if self.worker:
            self.worker.wake.set()   # compartilha a pasta nova no próximo ciclo
        return result

    def action(self, path, body):
        if path == '/api/importar':
            existing = playlist_import.find_existing(self.base, body.get('link'))
            if existing:   # mesma playlist já importada: oferece atualizar a lista em vez de duplicar
                return {'ok': False, 'existente': existing,
                        'mensagem': f'Esta playlist já está no painel (pasta "{existing}"). Nada foi importado.'}
            destino = str(body.get('destino') or '').strip()
            return self._importada(self.importer(self.base, body.get('link'), destino))
        if path == '/api/criar-manual':   # faixas digitadas, sem link; downloads desligados como na importação
            destino = str(body.get('destino') or '').strip()
            return self._importada(manual_import.create_project(self.base, body.get('nome'), body.get('faixas'), destino))
        if path == '/api/conta-soulseek':
            try:
                saved = self.conta.change(body.get('usuario'), body.get('senha'))
            except slskd_conta.ContaError as exc:
                raise ValueError(str(exc)) from None
            self._slskd_mudou()
            return {'ok': True, 'usuario': saved}
        if path == '/api/compartilhamento':
            if not isinstance(body.get('ativo'), bool):
                raise ValueError('Informe ativo: true ou false.')
            compartilhamento.definir(self.base, body['ativo'])
            if self.worker:
                self.worker.wake.set()   # o próximo ciclo regrava o slskd.yml e reinicia o slskd
            return {'ok': True, **self.compartilhamento()}
        if path == '/api/liberar-soulseek':
            if not self.worker:
                raise ValueError('O painel está sem o processo de downloads; nada a liberar.')
            try:
                self.worker.liberar()
            except (slskd_conta.ContaError, OSError) as exc:
                raise ValueError(str(exc)) from None
            log('Soulseek liberado pelo usuário: slskd desligado')
            return {'ok': True}
        if path == '/api/reconectar':
            # Mesma conta, slskd reiniciado: usado depois de fechar outro programa Soulseek.
            try:
                self.conta.restart()
            except (slskd_conta.ContaError, OSError) as exc:
                raise ValueError(str(exc)) from None
            self._slskd_mudou()
            return {'ok': True}
        if path == '/api/catalogos':
            return self.catalogos(body)
        if path == '/api/escolher-pasta':
            initial = body.get('inicial') or str(Path.home() / 'Music')
            if body.get('para') == 'biblioteca':
                chosen = self.chooser(initial, prompt='Escolha uma pasta com as suas músicas')
            else:
                chosen = self.chooser(initial)
            return {'caminho': chosen, 'cancelado': chosen is None}
        if path == '/api/biblioteca':
            action = body.get('acao')
            biblioteca_local.change_config(action, body.get('ativo') if action == 'ativo' else body.get('caminho'),
                                           self.biblioteca_path)
            return {'ok': True, **self.biblioteca()}
        root = self.root(body.get('pasta'))
        if path == '/api/iniciar':
            criteria_path = root / 'criterios_busca.json'
            criteria = json.loads(criteria_path.read_text(encoding='utf-8'))
            criteria.update(automatic_download_enabled=True, user_authorized_downloads=True,
                            status='downloads_authorized_in_painel', authorized_at=now())
            runner.atomic_json(criteria_path, criteria)
            (root / 'PARAR').unlink(missing_ok=True)
            registrar(eventos.record, root, 'downloads_ligados')
        elif path == '/api/pausar':
            (root / 'PARAR').write_text('Pausado pelo painel.\n', encoding='utf-8')
            registrar(eventos.record, root, 'pausada')
        elif path == '/api/rebuscar':
            positions = body.get('posicoes') or 'todas'
            if positions != 'todas' and not (isinstance(positions, list) and positions and
                                             all(isinstance(p, int) and p > 0 for p in positions)):
                raise ValueError('posicoes deve ser "todas" ou uma lista de números')
            retry_policy.request(root, positions)
            registrar(eventos.record, root, 'rebusca_pedida', detalhes={'posicoes': positions})
        elif path == '/api/atualizar-regras':
            result = atualizar_regras.update(root, APP_DIR, playlist_import.find_template(self.base))
            if self.worker:
                self.worker.wake.set()
            return result
        elif path == '/api/atualizar-lista':
            try:
                result = atualizar_lista.update(root, fetch=self.lista_fetch,
                                                api=self.worker.api() if self.worker else None)
            except ValueError as exc:   # playlist privada, sem internet...: ainda dá para procurar no disco
                found = self.conferir_biblioteca(root)
                if self.worker:
                    self.worker.wake.set()
                raise ValueError(str(exc) if found.get('erro') else f"{exc}\n\n{found['procura']}") from None
            registrar(eventos.record, root, 'lista_atualizada',
                      detalhes={key: result.get(key) for key in ('novas', 'sairam', 'voltaram')})
            result['biblioteca'] = self.conferir_biblioteca(root)   # as novas e as que ainda faltam: estão no disco?
            if self.worker:
                self.worker.wake.set()
            return dict(result, ok=True)
        elif path == '/api/adicionar-faixas':
            result = manual_import.add_tracks(root, body.get('faixas'))
            registrar(eventos.record, root, 'lista_atualizada',
                      detalhes={'novas': result['novas'], 'sairam': 0, 'voltaram': 0})
            result['biblioteca'] = self.conferir_biblioteca(root)
            if self.worker:
                self.worker.wake.set()
            return dict(result, ok=True)
        elif path == '/api/recarregar-previa':
            return dict(recarregar.preview(root), ok=True)
        elif path == '/api/recarregar':
            return self.recarregar(root, body)
        elif path == '/api/conferir-biblioteca':
            result = self.conferir_biblioteca(root)
            if result.get('erro'):
                raise ValueError(result['erro'])
            if self.worker:
                self.worker.wake.set()
            return dict(result, ok=True)
        elif path in ('/api/mostrar-arquivo', '/api/baixar-mesmo-assim'):
            position = body.get('posicao')
            if not isinstance(position, int) or isinstance(position, bool) or position < 1:
                raise ValueError('posicao inválida')
            if path == '/api/mostrar-arquivo':
                # Só o caminho que o próprio app gravou para esta faixa; o navegador nunca escolhe o arquivo.
                self.revealer(biblioteca_local.local_path(root, position))
                return {'ok': True}
            result = biblioteca_local.download_anyway(root, position)
            if self.worker:
                self.worker.wake.set()   # a faixa volta para a busca no próximo ciclo
            return result
        elif path == '/api/excluir-playlist-previa':
            return dict(excluir_playlist.plan(self.base, root), ok=True)
        elif path == '/api/excluir-playlist':
            if body.get('confirmacao') != 'excluir':
                raise ValueError('Para excluir a playlist, digite a palavra "excluir".')
            if not isinstance(body.get('apagar_arquivos'), bool):
                raise ValueError('Diga se os arquivos do disco também devem ser apagados.')
            result = excluir_playlist.delete(self.base, root, body['apagar_arquivos'],
                                             api=self.worker.api() if self.worker else None)
            registrar(eventos.record_general, self.base, 'playlist_excluida', detalhes={'nome': result['nome']})
            log(f"playlist excluída: {result['nome']} ({result['arquivos_apagados']} arquivo(s) apagado(s))")
            if self.worker:
                self.worker.wake.set()
            return dict(result, ok=True)
        elif path in ('/api/editar', '/api/excluir', '/api/versao-completa', '/api/ficar-com-curta'):
            return self.editar_ou_excluir(root, path, body)
        elif path == '/api/abrir':
            target = Path(painel_estado.playlist_state(root, now())['destino']) if body.get('alvo') == 'destino' else root
            if not target.is_dir():
                raise LookupError('Pasta ainda não existe')
            self.opener(target)
        else:
            raise LookupError('Ação desconhecida')
        if self.worker:
            self.worker.wake.set()
        return {'ok': True}


    def catalogos(self, body):
        """Token do Discogs: confere no próprio Discogs e grava só no Mac (chmod 600).
        Nunca é devolvido por esta API."""
        if body.get('remover') is True:
            nomes_alternativos.save_config(None, path=self.catalogos_path)
            return {'ok': True, 'discogs': False}
        token = body.get('discogs_token')
        if not isinstance(token, str) or not 20 <= len(token.strip()) <= 100 or any(c.isspace() for c in token.strip()):
            raise ValueError('Token inválido: cole o "personal access token" do Discogs (Settings → Developers).')
        token = token.strip()
        try:
            usuario = nomes_alternativos.discogs_identity(token, self.catalogos_opener)
        except Exception as exc:
            if getattr(exc, 'code', None) in (401, 403):
                raise ValueError('O Discogs recusou este token. Confira se copiou o token inteiro.') from None
            raise ValueError('Não consegui falar com o Discogs agora (' + type(exc).__name__ + '). Tente de novo.') from None
        nomes_alternativos.save_config(token, usuario, path=self.catalogos_path)
        return {'ok': True, 'discogs': True, 'discogs_usuario': usuario}

    def editar_ou_excluir(self, root, path, body):
        position = body.get('posicao')
        if not isinstance(position, int) or isinstance(position, bool) or position < 1:
            raise ValueError('posicao inválida')
        if path == '/api/excluir':
            # Conferido aqui também, não só na tela: nada é excluído sem a palavra.
            if not edicoes.confirmed(body.get('confirmacao')):
                raise ValueError(f'Para excluir, digite a palavra "{edicoes.CONFIRM_WORD}".')
            op = {'op': 'excluir', 'position': position}
        elif path == '/api/versao-completa':
            op = versao_completa.op_from_offer(root, position)
        elif path == '/api/ficar-com-curta':
            op = {'op': 'ficar_com_curta', 'position': position}
        else:
            names, title = edicoes.clean_input(body.get('artistas'), body.get('titulo'))
            op = {'op': 'editar', 'position': position, 'artists': names, 'title': title}
            duration = edicoes.clean_duration(body.get('duracao'))
            if duration:
                op['duration_ms'] = duration
        track = edicoes.check(root, op)
        if op['op'] == 'editar' and body.get('palpite') is True:   # aceito com um clique: registra a origem
            guess = palpites.for_track(palpites.load(root), track)
            if guess:
                op['palpite'] = {'fontes': guess.get('fontes'), 'em': now()}
                if op.get('duration_ms') and guess.get('duration_ms') == op['duration_ms']:
                    op['duration_from'] = 'catalogo'
        edicoes.request(root, op)
        try:
            result = edicoes.apply(root, api=self.worker.api() if self.worker else None)
        except RuntimeError:
            if self.worker:
                self.worker.wake.set()
            return {'ok': True, 'aplicado': False,
                    'mensagem': 'Esta playlist está numa rodada de downloads agora; a alteração entra assim que a rodada terminar.'}
        for refused in result['recusados']:
            if refused.get('position') == position:
                raise ValueError(refused['motivo'])
        if op['op'] == 'versao_completa':
            self.conferir_biblioteca(root, [position])   # a completa já está no computador?
        if self.worker:
            self.worker.wake.set()
        return {'ok': True, 'aplicado': True}


def make_handler(painel):
    allowed_hosts = {f'127.0.0.1:{painel.port}', f'localhost:{painel.port}'}

    class Handler(BaseHTTPRequestHandler):
        server_version = 'SoulseekPlaylist'

        def log_message(self, fmt, *args):
            return

        def send(self, status, payload, content_type='application/json; charset=utf-8'):
            body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                             "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; media-src 'self' blob:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def guard(self):
            if self.headers.get('Host') not in allowed_hosts:
                self.send(403, {'erro': 'Host não permitido'})
                return False
            return True

        def do_GET(self):
            if not self.guard():
                return
            url = urlparse(self.path)
            try:
                if url.path in ('/', '/index.html'):
                    self.send(200, render_page(INDEX), 'text/html; charset=utf-8')
                elif url.path in ('/ajuda', '/ajuda.html'):
                    self.send(200, render_page(AJUDA), 'text/html; charset=utf-8')
                elif url.path == '/api/estado':
                    self.send(200, painel.estado())
                elif url.path.startswith('/fontes/') and url.path[len('/fontes/'):] in FONTE_ARQUIVOS:
                    name = url.path[len('/fontes/'):]
                    if not (FONTES / name).is_file():
                        raise LookupError('Ícone não instalado')
                    self.send(200, (FONTES / name).read_bytes(), FONTE_ARQUIVOS[name])
                elif url.path == '/api/playlist':
                    self.send(200, painel.playlist(parse_qs(url.query).get('pasta', [''])[0]))
                elif url.path in ('/analytics', '/analytics.html'):
                    self.send(200, render_page(ANALYTICS), 'text/html; charset=utf-8')
                elif url.path == '/api/analytics':
                    query = parse_qs(url.query)
                    self.send(200, painel.analytics(query.get('pasta', [''])[0], query.get('dias', [''])[0]))
                elif url.path == '/api/eventos.csv':
                    root = painel.root(parse_qs(url.query).get('pasta', [''])[0])
                    registrar(eventos.observe, root)
                    self.send(200, eventos.to_csv(root), 'text/csv; charset=utf-8')
                else:
                    self.send(404, {'erro': 'Não encontrado'})
            except LookupError as exc:
                self.send(404, {'erro': str(exc)})

        def do_POST(self):
            if not self.guard():
                return
            # Cabeçalho próprio + JSON: outro site aberto no navegador não consegue
            # enviar isso sem um preflight CORS, que este servidor nunca autoriza.
            if self.headers.get('X-Painel') != '1' or \
                    not (self.headers.get('Content-Type') or '').startswith('application/json'):
                self.send(403, {'erro': 'Requisição recusada'})
                return
            length = int(self.headers.get('Content-Length') or 0)
            if length > MAX_BODY:
                self.send(413, {'erro': 'Requisição grande demais'})
                return
            try:
                body = json.loads(self.rfile.read(length) or b'{}')
                if not isinstance(body, dict):
                    raise ValueError('JSON inválido')
                if urlparse(self.path).path == '/api/ouvir':
                    data, mime = painel.ouvir(body.get('pasta'), body.get('posicao'))
                    self.send(200, data, mime)
                    return
                self.send(200, painel.action(urlparse(self.path).path, body))
            except playlist_import.ImportacaoError as exc:
                self.send(400, {'erro': str(exc)})
            except LookupError as exc:
                self.send(404, {'erro': str(exc)})
            except (ValueError, RuntimeError) as exc:
                self.send(400, {'erro': str(exc)})
            except Exception as exc:
                log('erro: ' + type(exc).__name__ + ': ' + str(exc))
                self.send(500, {'erro': 'Erro interno (' + type(exc).__name__ + ')'})

        def do_OPTIONS(self):
            self.send(405, {'erro': 'Não permitido'})

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--base', type=Path, default=Path.home() / 'Music/Soulseek-Playlist')
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--sem-worker', action='store_true', help='Só o painel, sem rodar downloads.')
    args = parser.parse_args(argv)
    worker = None if args.sem_worker else Worker(args.base, shares_config=slskd_conta.CONFIG,
                                                transfers_db=slskd_conta.CONFIG.parent / 'data' / 'transfers.db')
    painel = Painel(args.base, worker, port=args.port, shares_config=slskd_conta.CONFIG)
    if worker:
        painel.identificador = Identificador(args.base, worker)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(painel))
    registrar(eventos.record_general, args.base, 'painel_abriu')
    if worker:
        worker.start()
        painel.identificador.start()
    log(f'painel em http://127.0.0.1:{args.port}/ (base {args.base})')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if worker:
            worker.stop()
            painel.identificador.stop()
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
