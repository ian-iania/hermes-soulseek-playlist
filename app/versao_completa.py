"""Trocar a edição curta de uma faixa pela versão completa.

duracao_real.py descobre se existe; aqui fica o que o app faz com a resposta:

- confiança alta: a troca é pedida sozinha;
- confiança média: o painel mostra a oferta e espera o clique;
- confiança baixa: ignorada.

Trocar = a faixa passa a procurar a duração (e os nomes) da versão completa e volta para
a fila. O arquivo curto NÃO sai nessa hora: ele só vai para a Lixeira depois que a versão
completa chegar e passar na conferência (concluir). Até lá, "Ficar com a curta" desfaz tudo.
Só vão para a Lixeira arquivos que o próprio app baixou e entregou; músicas da biblioteca
do usuário nunca são tocadas.

As respostas dos catálogos ficam em <playlist>/versoes.json. As trocas entram pela mesma
fila das edições (EDICOES.json), com a trava da playlist.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import duracao_real
import nomes_alternativos as na
import retry_policy
from runner import Runner, atomic_json

FILE = 'versoes.json'
SHORT_MS = 5 * 60_000            # faixa abaixo disso é conferida
FRESH_SECONDS = 30 * 86400       # "não existe versão longa" vale por 30 dias
RETRY_SECONDS, MAX_PASSES = 900, 3   # catálogo fora do ar: até 3 voltas, de 15 em 15 min
TRASH_RETRY_SECONDS = 3600
OPS = ('versao_completa', 'ficar_com_curta')
# O que descreve o arquivo entregue: sai do registro quando a faixa volta para a fila.
_DELIVERED = ('final_path', 'source_path', 'source_sha256', 'final_sha256', 'source_audio', 'final_audio', 'converted',
              'conversion', 'lossless_copy', 'bit_perfect_pcm_verified', 'acceptance_status',
              'device_compatibility_verified', 'verified_at', 'download_verified')
_TRANSFER = ('candidates', 'candidate', 'batch_id', 'transfer_id', 'transfer_state', 'bytes_transferred',
             'last_progress_at', 'enqueue_confirmed', 'attempts', 'errors')
_LOCAL = ('exists_in_other_library', 'skip_download', 'external_library_source', 'local_path', 'local_format',
          'local_copies', 'local_checked_at', 'local_lower_quality')
_lock = threading.RLock()        # o painel, o worker e o identificador mexem no versoes.json


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def load(root):
    data = _read(Path(root) / FILE, {})
    return data if isinstance(data, dict) else {}


# --- identificar ------------------------------------------------------------

def eligible(track):
    return (0 < int(track.get('duration_ms') or 0) < SHORT_MS and (track.get('source') or 'spotify') == 'spotify'
            and not track.get('excluded') and not track.get('removed_from_source')
            and not track.get('version_requires_review') and not track.get('versao_completa'))


def _same(entry, track):
    return bool(entry) and entry.get('titulo') == track.get('title') and entry.get('duracao_ms') == track.get('duration_ms')


def _valid(entry, track, now):
    if not _same(entry, track):
        return False
    status = (entry.get('resultado') or {}).get('status')
    return bool(entry.get('decisao')) or status == 'completa' or (
        status == 'sem_versao_longa' and now - float(entry.get('em') or 0) < FRESH_SECONDS)


def start(root, now=None):
    """Pede a conferência das faixas curtas. Devolve quantas há."""
    now = time.time() if now is None else now
    tracks = [t for t in (_read(Path(root) / 'playlist.json', {}) or {}).get('tracks') or [] if eligible(t)]
    with _lock:
        data = load(root)
        data['trabalho'] = {'pedido_em': now, 'volta': 1, 'a_partir_de': now} if tracks else None
        atomic_json(Path(root) / FILE, data)
    return len(tracks)


def step(root, now=None, find=None):
    """Confere uma faixa. True se ainda há o que fazer agora.

    No fim, pede as trocas de confiança alta de uma vez (cada pedido encerra a rodada em andamento)."""
    root, find = Path(root), find or duracao_real.find
    now = time.time() if now is None else now
    data = load(root)
    job = data.get('trabalho')
    if not job or now < float(job.get('a_partir_de') or 0):
        return False
    entries = data.get('faixas') or {}
    tracks = [t for t in (_read(root / 'playlist.json', {}) or {}).get('tracks') or [] if eligible(t)]
    todo = [t for t in tracks if not _valid(entries.get(str(t['position'])), t, now)
            and (not _same(entries.get(str(t['position'])), t)
                 or entries[str(t['position'])].get('volta') != [job['pedido_em'], job['volta']])]
    if todo:
        track = todo[0]
        try:
            result = find(track)
        except Exception as exc:
            result = {'status': 'sem_resposta', 'erros': [type(exc).__name__]}
        with _lock:
            data = load(root)
            data.setdefault('faixas', {})[str(track['position'])] = {
                'titulo': track.get('title'), 'duracao_ms': track.get('duration_ms'), 'em': now,
                'volta': [job['pedido_em'], job['volta']], 'resultado': result}
            atomic_json(root / FILE, data)
        return True
    unanswered = [t for t in tracks if (entries[str(t['position'])].get('resultado') or {}).get('status') == 'sem_resposta']
    _request_sure(root, tracks, entries)
    with _lock:
        data = load(root)
        if unanswered and job['volta'] < MAX_PASSES:
            data['trabalho'] = dict(job, volta=job['volta'] + 1, a_partir_de=now + RETRY_SECONDS)
        else:
            data['trabalho'] = None
        atomic_json(root / FILE, data)
    return False


def _request_sure(root, tracks, entries):
    import edicoes   # aqui para não criar importação circular
    pending = edicoes.pending_positions(root)
    for track in tracks:
        entry = entries.get(str(track['position'])) or {}
        result = entry.get('resultado') or {}
        if (result.get('status') == 'completa' and result.get('confianca') == 'alta' and not entry.get('decisao')
                and track['position'] not in pending and supported(root)):
            edicoes.request(root, op_for(track, result, automatica=True))


def progress(root, tracks):
    """Andamento da conferência para o painel, ou None."""
    data = load(root)
    if not data.get('trabalho'):
        return None
    entries, now = data.get('faixas') or {}, time.time()
    short = [t for t in tracks if eligible(t)]
    done = sum(_valid(entries.get(str(t['position'])), t, now) for t in short)
    return {'conferidas': done, 'total': len(short), 'esperando_ate': data['trabalho'].get('a_partir_de')
            if data['trabalho'].get('volta', 1) > 1 else None}


def offer(data, track):
    """Oferta de confiança média a mostrar para a faixa, ou None."""
    entry = (data.get('faixas') or {}).get(str(track.get('position')))
    result = (entry or {}).get('resultado') or {}
    if (not eligible(track) or not _same(entry, track) or entry.get('decisao') or result.get('status') != 'completa'
            or result.get('confianca') == 'baixa'):
        return None
    return {'duracao': duracao_real.clock_text(result['segundos']), 'fontes': result['fontes'],
            'titulo': result.get('titulo'), 'link': result.get('link'), 'confianca': result['confianca']}


def _decide(root, position, decision):
    with _lock:
        data = load(root)
        entry = (data.get('faixas') or {}).get(str(position))
        if entry is not None:
            entry['decisao'] = decision
            atomic_json(Path(root) / FILE, data)


# --- nomes da versão completa -----------------------------------------------

_SHORT_LABEL = re.compile(r'\s*\b(?:radio|short|single)\s+(?:edit|mix|version|cut)\b', re.I)
_ANY_LABEL = re.compile(r'\b(?:remix|rmx|mix|edit|rework|version|dub)\b(?!.*\b(?:remix|rmx|mix|edit|rework|version|dub)\b)', re.I)


def long_names(title, result):
    """(título novo, outros nomes aceitos) da versão completa."""
    catalog = result.get('titulos_catalogo') or []
    extended = any(re.search(r'\bextended\b', t, re.I) for t in result.get('titulos') or [])
    base = re.sub(r'\s*[(\[]\s*[)\]]|\s+-\s*$', '', _SHORT_LABEL.sub('', str(title))).strip()
    _, version = duracao_real.split_title(base)
    names = [base] + catalog
    if version:   # remix: "Rosea - Fulano Remix" -> "Rosea (Fulano Extended Remix)"
        head, dash, tail = base.partition(' - ')
        plain = f'{head} ({tail})' if dash and '(' not in base else base
        longer = _ANY_LABEL.sub(lambda m: 'Extended ' + m.group(0), plain, count=1)
        as_mix = _ANY_LABEL.sub('Extended Mix', plain, count=1)
        names += [plain, longer, as_mix]
        chosen = longer if extended and not re.search(r'\bextended\b', plain, re.I) else plain
    else:
        song = na.short_title(base)
        names += [song + suffix for suffix in ('', ' (Extended Mix)', ' (Extended)', ' (Extended Version)', ' (Original Mix)')]
        labelled = [t for t in catalog if na.norm(t) != na.norm(title)]
        chosen = song + ' (Extended Mix)' if extended else labelled[0] if labelled else song + ' (Original Mix)'
    if chosen.casefold() == str(title).casefold():   # o arquivo novo não pode ter o nome do curto
        chosen += ' [Full Version]'
    return chosen, sorted({n for n in names if n and n != chosen})


def op_for(track, result, automatica=False):
    return {'op': 'versao_completa', 'position': track['position'], 'automatica': automatica,
            'titulo_atual': track.get('title'), 'duracao_atual_ms': track.get('duration_ms'),
            'versao': {k: result.get(k) for k in ('segundos', 'confianca', 'fontes', 'titulo', 'link', 'titulos',
                                                  'titulos_catalogo')}}


def op_from_offer(root, position):
    """Pedido de troca a partir do que está guardado (o navegador só manda a posição)."""
    track = next((t for t in (_read(Path(root) / 'playlist.json', {}) or {}).get('tracks') or []
                  if t.get('position') == position), None)
    if track is None:
        raise LookupError('Faixa não encontrada')
    data = load(root)
    if offer(data, track) is None:
        raise ValueError('Não há versão completa para oferecer nesta faixa.')
    return op_for(track, data['faixas'][str(position)]['resultado'])


# --- trocar e desfazer ------------------------------------------------------

def supported(root):
    """A cópia do código da playlist aceita os nomes da versão completa?"""
    copy = Path(root) / 'app' / 'matching.py'
    try:
        return 'titulos_equivalentes' in copy.read_text(encoding='utf-8')
    except OSError:
        return True


def check_op(root, track, op):
    if track.get('excluded') or track.get('removed_from_source'):
        raise ValueError('Esta faixa não está mais na lista.')
    if op['op'] == 'versao_completa':
        if track.get('versao_completa'):
            raise ValueError('Esta faixa já foi trocada pela versão completa.')
        if not supported(root):
            raise ValueError('Esta playlist usa uma cópia antiga do código. Clique em "Recarregar" e tente de novo.')
        if op.get('titulo_atual') != track.get('title') or op.get('duracao_atual_ms') != track.get('duration_ms'):
            raise ValueError('A faixa mudou depois da conferência; recarregue a playlist.')


def _downloads(root, position):
    return Path(root).parent / 'Downloads' / Path(root).name / f'{int(position):03d}'


def _set_aside(root, position, stamp):
    """Guarda os downloads anteriores numa subpasta: um arquivo novo com o mesmo nome não pode esbarrar neles."""
    folder = _downloads(root, position)
    files = [p for p in folder.iterdir() if p.is_file() and not p.is_symlink()] if folder.is_dir() else []
    if not files:
        return None
    target = folder / 'anteriores' / stamp
    target.mkdir(parents=True, exist_ok=True)
    for path in files:
        shutil.move(str(path), str(target / path.name))
    return str(target)


def _stamp(now):
    return datetime.datetime.fromtimestamp(now).strftime('%Y%m%d-%H%M%S')


def _cancel(record, api):
    if Runner.active(record) and api is not None and record.get('transfer_id'):
        try:
            api.cancel(record['candidate']['username'], record['transfer_id'])
        except Exception:
            pass   # o arquivo curto que ainda chegar fica em Downloads e não é entregue


def requeue(record, root, now, reason, api=None):
    """Devolve a faixa para a busca do zero. O arquivo entregue continua no disco."""
    _cancel(record, api)
    aside = _set_aside(root, record['position'], _stamp(now))
    for key in _DELIVERED + _LOCAL:
        record.pop(key, None)
    retry_policy.reset(record, root, now, reason)
    return aside


def apply_op(root, track, record, now, op, api=None):
    if op['op'] == 'ficar_com_curta':
        return _keep_short(root, track, record, now, api)
    version, old = op['versao'], {k: track.get(k) for k in ('title', 'duration_ms', 'duration_display', 'search_query')}
    title, others = long_names(track['title'], version)
    artist = (na._artist_names(track) or [''])[0]
    if record is not None:
        delivered = None
        if record.get('status') == 'completed_verified' and record.get('final_path'):
            delivered = {k: record[k] for k in _DELIVERED + _TRANSFER if k in record}
        record.pop('local_ignored', None)   # a completa pode estar no computador, mesmo que a curta tenha sido ignorada
        aside = requeue(record, root, now, 'manual_versao_completa', api)
        if delivered:
            record['edicao_curta'] = {'registro': delivered, 'downloads': aside, 'em': now}
    track.update(title=title, duration_ms=int(version['segundos']) * 1000, titulos_equivalentes=others,
                 duration_display=duracao_real.clock_text(version['segundos']), search_query=(artist + ' ' + title).strip(),
                 versao_completa={'em': now, 'automatica': bool(op.get('automatica')), 'curta': old,
                                  'confianca': version.get('confianca'), 'fontes': version.get('fontes'),
                                  'link': version.get('link')})
    track.pop('alternativas', None)
    track.pop('alternativas_consultadas_em', None)
    _decide(root, track['position'], 'trocada')


def _keep_short(root, track, record, now, api):
    version = track.get('versao_completa')
    if version:
        if record is not None and record.get('status') == 'completed_verified':
            raise ValueError('A versão completa já foi baixada; a curta está na Lixeira.')
        track.update({k: v for k, v in version['curta'].items() if v is not None})
        for key in ('versao_completa', 'titulos_equivalentes', 'alternativas', 'alternativas_consultadas_em'):
            track.pop(key, None)
        if record is not None:
            saved = record.pop('edicao_curta', None)
            requeue(record, root, now, 'manual_ficar_com_curta', api)
            if saved and Path(saved['registro'].get('final_path') or '').is_file():
                record.update(saved['registro'])
                record['status'] = 'completed_verified'
                aside = Path(saved['downloads']) if saved.get('downloads') else None
                if aside and aside.is_dir():   # o runner reconfere a entrega com o download original no lugar
                    for path in aside.iterdir():
                        shutil.move(str(path), str(_downloads(root, track['position']) / path.name))
    _decide(root, track['position'], 'curta')


# --- depois que a completa chega --------------------------------------------

def to_trash(path, run=subprocess.run, home=None):
    """Move para a Lixeira do macOS. OSError se não conseguir (o arquivo fica onde está)."""
    if os.path.exists('/usr/bin/trash') and home is None:
        result = run(['/usr/bin/trash', str(path)], capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise OSError((result.stderr or 'trash falhou').strip()[:200])
        return
    folder = Path(home or Path.home()) / '.Trash'
    if not folder.is_dir():
        raise OSError('Lixeira não encontrada')
    target, n = folder / Path(path).name, 1
    while target.exists():
        n += 1
        target = folder / f'{Path(path).stem} {n}{Path(path).suffix}'
    shutil.move(str(path), str(target))


def _inside(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def _short_files(root, record, output_dir):
    """Arquivos da edição curta que o app baixou e entregou, cada um conferido."""
    saved = record['edicao_curta']
    old = saved['registro']
    wanted = [(p, output_dir) for p in (old.get('final_path'), (old.get('lossless_copy') or {}).get('path')) if p]
    if saved.get('downloads'):
        folder = Path(saved['downloads'])
        wanted += [(str(p), _downloads(root, record['position'])) for p in (folder.iterdir() if folder.is_dir() else [])]
    keep = {record.get('final_path'), (record.get('lossless_copy') or {}).get('path'), record.get('source_path')}
    return [Path(p) for p, parent in wanted
            if p not in keep and Path(p).is_file() and not Path(p).is_symlink() and _inside(p, parent)]


def _finished(record, now):
    saved = record.get('edicao_curta')
    return (bool(saved) and record.get('status') == 'completed_verified' and bool(record.get('final_path'))
            and Path(record['final_path']).is_file()
            and now - float(saved.get('lixeira_falhou_em') or 0) >= TRASH_RETRY_SECONDS)


def finish(root, now=None, trash=to_trash):
    """Versão completa entregue e conferida: a curta vai para a Lixeira. RuntimeError com runner ativo."""
    from excluir_playlist import output_dir_of
    from runner import single_instance
    root, now = Path(root), time.time() if now is None else now
    path = root / 'progresso.json'
    if not any(_finished(r, now) for r in ((_read(path, {}) or {}).get('tracks') or {}).values()):
        return []
    done = []
    with single_instance(root):
        data = _read(path, {}) or {}
        output_dir = output_dir_of(root, _read(root / 'criterios_busca.json', {}))
        for record in (data.get('tracks') or {}).values():
            if not _finished(record, now):
                continue
            moved, failed = [], None
            for item in _short_files(root, record, output_dir):
                try:
                    trash(item)
                    moved.append(str(item))
                except (OSError, subprocess.SubprocessError) as exc:
                    failed = str(exc)
            if failed:
                record['edicao_curta'].update(lixeira_falhou_em=now, erro=failed)
            else:
                record.pop('edicao_curta')
                record['curta_na_lixeira'] = {'em': now, 'arquivos': moved}
            done.append({'position': record['position'], 'arquivos': moved, 'erro': failed})
        atomic_json(path, data)
    return done
