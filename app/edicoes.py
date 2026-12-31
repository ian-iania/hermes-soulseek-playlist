"""Editar e excluir faixas de uma playlist (pedidos feitos no painel).

Editar troca artista e título e devolve a faixa para a busca com o novo nome:
o estado da faixa é zerado e as buscas antigas dela são arquivadas (o runner
reaproveita buscas salvas sem conferir o texto, então elas precisam sair).

Excluir tira a faixa da lista: ela fica marcada como excluída no playlist.json
(as posições não mudam, o que mantém o progresso válido) e como pulada no
progresso.json, o que também é respeitado pelas cópias antigas do runner.
Arquivos já prontos no disco não são apagados.

Mesmo padrão da re-busca: o pedido é gravado em EDICOES.json e aplicado com a
trava da playlist. Se o runner estiver rodando, ele encerra a rodada ao ver o
pedido, e o worker aplica no ciclo seguinte.
"""

import json
import threading
import time
from collections import Counter
from pathlib import Path

import retry_policy
import versao_completa
from runner import EDIT_REQUEST_FILE, Runner, atomic_json, single_instance, track_identity

CONFIRM_WORD = 'excluir'
MAX_TEXT = 200
_lock = threading.Lock()   # o painel atende pedidos em várias threads


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def clean_input(artists, title):
    """Valida o que o usuário digitou. Artistas: texto separado por vírgula ou lista."""
    if isinstance(artists, str):
        artists = artists.split(',')
    if not isinstance(artists, list) or not isinstance(title, str):
        raise ValueError('Informe artista e título.')
    names = [' '.join(str(name).split()) for name in artists if str(name).strip()]
    title = ' '.join(title.split())
    if not names:
        raise ValueError('Informe pelo menos um artista: a busca no Soulseek depende dele.')
    if not title:
        raise ValueError('Informe o título da faixa.')
    if len(title) > MAX_TEXT or any(len(name) > MAX_TEXT for name in names) or len(names) > 10:
        raise ValueError('Texto longo demais.')
    if any(ord(char) < 32 for char in title + ''.join(names)):
        raise ValueError('Texto com caracteres inválidos.')
    return names, title


MIN_DURATION_MS, MAX_DURATION_MS = 30_000, 20 * 60_000
NEEDS_DURATION = ('Este vídeo não informa a duração. Preencha a duração (minutos:segundos, como 6:15): '
                  'é ela que confere se o arquivo achado é a mesma faixa.')


def clean_duration(value):
    """Duração digitada ("6:15") ou vinda do palpite (milissegundos). None quando vazia."""
    if value is None or value == '':
        return None
    if isinstance(value, str):
        parts = value.strip().split(':')
        if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts) or any(int(p) >= 60 for p in parts[1:]):
            raise ValueError('Duração inválida: use minutos:segundos, como 6:15.')
        seconds = 0
        for part in parts:
            seconds = seconds * 60 + int(part)
        value = seconds * 1000
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError('Duração inválida: use minutos:segundos, como 6:15.')
    if not MIN_DURATION_MS <= value <= MAX_DURATION_MS:
        raise ValueError('A duração precisa estar entre 0:30 e 20:00.')
    return value


def _check_duration(track, op):
    if not int(track.get('duration_ms') or 0) and not op.get('duration_ms'):
        raise ValueError(NEEDS_DURATION)


def confirmed(word):
    return isinstance(word, str) and word.strip().casefold() == CONFIRM_WORD


def edit_blocker(track, record):
    """Por que a faixa não pode ser editada agora (texto para o usuário) ou None."""
    record = record or {}
    status = record.get('status')
    if track.get('excluded'):
        return 'Esta faixa foi excluída.'
    if track.get('removed_from_source'):
        return 'Esta faixa saiu da playlist.'
    if status == 'completed_verified':
        return 'Esta faixa já está pronta; não dá para editar.'
    if status == 'exists_in_other_library':
        return 'Esta faixa já está na sua biblioteca.'
    if Runner.active(record) or status in ('queued', 'downloading', 'enqueue_intent', 'enqueue_unknown'):
        return ('Esta faixa está na fila ou baixando. Espere terminar (ou falhar) para editar, '
                'ou exclua a faixa.')
    return None


def _find(catalog, position):
    for track in catalog.get('tracks') or []:
        if int(track.get('position', 0)) == int(position):
            return track
    raise LookupError('Faixa não encontrada')


def check(root, op):
    """Confere o pedido contra o estado atual, antes de gravá-lo."""
    root = Path(root)
    catalog = _read(root / 'playlist.json', {})
    track = _find(catalog, op['position'])
    record = ((_read(root / 'progresso.json', {}) or {}).get('tracks') or {}).get(str(op['position']))
    if op['op'] == 'editar':
        blocker = edit_blocker(track, record)
        if blocker:
            raise ValueError(blocker)
        _check_duration(track, op)
    elif op['op'] in versao_completa.OPS:
        versao_completa.check_op(root, track, op)
    elif track.get('excluded'):
        raise ValueError('Esta faixa já foi excluída.')
    return track


def request(root, op):
    """Grava o pedido (editar/excluir) para ser aplicado com a trava da playlist."""
    root = Path(root)
    op = dict(op, requested_at=time.time())
    with _lock:
        pending = _read(root / EDIT_REQUEST_FILE, {}).get('pedidos') or []
        pending.append(op)
        atomic_json(root / EDIT_REQUEST_FILE, {'pedidos': pending})


def pending_positions(root):
    pending = _read(Path(root) / EDIT_REQUEST_FILE, {}).get('pedidos') or []
    return {int(op.get('position', 0)) for op in pending if isinstance(op, dict)}


def _edit(track, record, root, now, op):
    track.setdefault('edit_history', []).append({
        'at': now, 'title': track.get('title'), 'artists_display': track.get('artists_display')})
    names = op['artists']
    track.update(title=op['title'], artists=[{'name': name} for name in names],
                 artists_display=', '.join(names), search_query=names[0] + ' ' + op['title'],
                 version_requires_review=False, review_reason=None, alternate_reading=None,
                 title_reading='editado', edited_by_user=True)
    if op.get('duration_ms') and not int(track.get('duration_ms') or 0):   # vídeo sem duração
        seconds = op['duration_ms'] // 1000
        track.update(duration_ms=op['duration_ms'], duration_display=f'{seconds // 60}:{seconds % 60:02d}',
                     duration_from=op.get('duration_from') or 'usuario')
    if op.get('palpite'):
        track['accepted_guess'] = op['palpite']
    track.pop('titulos_equivalentes', None)       # idem os nomes da versão completa
    track.pop('alternativas', None)               # nomes de catálogo eram do nome antigo
    track.pop('alternativas_consultadas_em', None)
    if record is not None:
        retries = int(record.get('retry_count') or 0)
        retry_policy.reset(record, root, now, 'manual_edicao')   # arquiva buscas antigas e volta para a busca
        if retries:
            record['retry_count'] = retries
        else:
            record.pop('retry_count', None)
        record['edited_at'] = now


def _delete(track, record, now, api):
    track['excluded'] = True
    track['excluded_at'] = now
    if Runner.active(record) and api is not None:
        try:  # para de baixar algo que o usuário não quer mais
            api.cancel(record['candidate']['username'], record['transfer_id'])
        except Exception:
            pass
    record['skip_download'] = True
    record['removed_by_user'] = True
    record.pop('next_retry_at', None)
    if record.get('status') != 'completed_verified':
        record['status'] = 'skipped_by_user'


def apply(root, now=None, api=None):
    """Aplica os pedidos pendentes. RuntimeError se o runner estiver ativo."""
    root = Path(root)
    request_path = root / EDIT_REQUEST_FILE
    if not request_path.exists():
        return {'aplicados': [], 'recusados': []}
    now = time.time() if now is None else now
    with single_instance(root):
        with _lock:
            ops = _read(request_path, {}).get('pedidos') or []
            request_path.unlink(missing_ok=True)
        catalog = _read(root / 'playlist.json', None)
        if not isinstance(catalog, dict):
            return {'aplicados': [], 'recusados': [{'pedido': op, 'motivo': 'playlist.json ilegível'} for op in ops]}
        progress_path = root / 'progresso.json'
        progress = _read(progress_path, None)
        records = (progress or {}).get('tracks') or {}
        done, refused = [], []
        for op in ops:
            try:
                track = _find(catalog, op.get('position', 0))
                key = str(track['position'])
                record = records.get(key)
                if op.get('op') == 'editar':
                    blocker = edit_blocker(track, record)
                    if blocker:
                        raise ValueError(blocker)
                    names, title = clean_input(op.get('artists'), op.get('title'))
                    duration = clean_duration(op.get('duration_ms'))
                    _check_duration(track, dict(op, duration_ms=duration))
                    _edit(track, record, root, now, dict(op, artists=names, title=title, duration_ms=duration))
                elif op.get('op') in versao_completa.OPS:
                    versao_completa.check_op(root, track, op)
                    versao_completa.apply_op(root, track, record, now, op, api)
                elif op.get('op') == 'excluir':
                    if track.get('excluded'):
                        raise ValueError('Esta faixa já foi excluída.')
                    if record is None:
                        # Sem registro, uma cópia antiga do runner buscaria a faixa: cria um.
                        field, value = track_identity(track)
                        record = records[key] = {'position': track['position'], field: value}
                    _delete(track, record, now, api)
                else:
                    raise ValueError('Pedido desconhecido')
                done.append({'position': track['position'], 'op': op['op']})
            except (LookupError, ValueError, OSError) as exc:
                refused.append({'position': op.get('position'), 'op': op.get('op'), 'motivo': str(exc)})
        if done:
            atomic_json(root / 'playlist.json', catalog)
            if records:
                progress = progress if isinstance(progress, dict) else {'schema_version': 1, 'total': len(catalog['tracks'])}
                progress['tracks'] = records
                progress['counts'] = dict(Counter(r.get('status') for r in records.values()))
                progress['updated_at'] = now
                atomic_json(progress_path, progress)
        return {'aplicados': done, 'recusados': refused}
