"""Re-busca de faixas que não baixaram.

Quem compartilha uma faixa no Soulseek pode estar offline agora e online mais
tarde, então uma falha não é definitiva. Duas formas de tentar de novo:

- automática: cada faixa que falhou volta para a busca depois de 30 min, 1 h,
  2 h, 4 h e, a partir daí, a cada 6 h, durante 7 dias desde a primeira falha;
  uma fila remota parada há 6 h sem nenhum byte é cancelada e volta para a busca;
- manual: o usuário pede "rebuscar agora" (todas ou algumas faixas), o que
  também reabre a janela de 7 dias.

Só mexe no progresso.json com o lock da playlist (o mesmo do runner), então
nunca concorre com um runner ativo.
"""

import datetime
import json
import shutil
import time
from collections import Counter
from pathlib import Path

from runner import ApiError, atomic_json, single_instance

RETRYABLE = {'notfound', 'transfer_failed', 'validation_failed', 'search_error'}
REMOTE_QUEUE = {'queued', 'queued_pending', 'downloading'}
SCHEDULE_SECONDS = (1800, 3600, 7200, 14400, 21600)
WINDOW_SECONDS = 7 * 86400
STALLED_QUEUE_SECONDS = 6 * 3600
REQUEST_FILE = 'REBUSCAR.json'
_CLEARED = ('candidates', 'candidate', 'batch_id', 'transfer_id', 'transfer_state', 'bytes_transferred',
            'last_progress_at', 'enqueue_confirmed', 'attempts', 'errors', 'last_failure_status',
            'error_type', 'next_retry_at')


def delay(retry_count):
    return SCHEDULE_SECONDS[min(int(retry_count), len(SCHEDULE_SECONDS) - 1)]


def schedule(record, now):
    """Marca quando a faixa volta para a busca. Devolve True se mudou algo."""
    before = (record.get('next_retry_at'), record.get('retry_exhausted'), record.get('first_failed_at'))
    if record.get('status') in RETRYABLE:
        if record.get('first_failed_at') is None:
            record['first_failed_at'] = now
        if not record.get('retry_exhausted') and record.get('next_retry_at') is None:
            if now - record['first_failed_at'] >= WINDOW_SECONDS:
                record['retry_exhausted'] = True
            else:
                record['next_retry_at'] = now + delay(record.get('retry_count', 0))
    else:
        record.pop('next_retry_at', None)
        if record.get('status') == 'completed_verified':
            record.pop('retry_exhausted', None)
    return before != (record.get('next_retry_at'), record.get('retry_exhausted'), record.get('first_failed_at'))


def stalled_remote_queue(record, now):
    return (record.get('status') in REMOTE_QUEUE and not record.get('bytes_transferred')
            and bool(record.get('transfer_id')) and bool((record.get('candidate') or {}).get('username'))
            and now - float(record.get('last_progress_at') or now) >= STALLED_QUEUE_SECONDS)


def due(records, now, forced=None):
    """Posições que voltam para a busca agora: (chave, motivo)."""
    result = []
    for key, record in records.items():
        status = record.get('status')
        if forced is not None and (forced == 'todas' or int(record.get('position', 0)) in forced):
            if status in RETRYABLE:
                result.append((key, 'manual'))
            elif status in REMOTE_QUEUE and not record.get('bytes_transferred') and record.get('transfer_id'):
                result.append((key, 'manual_fila_remota'))
            continue
        if status in RETRYABLE and not record.get('retry_exhausted') and \
                record.get('next_retry_at') is not None and record['next_retry_at'] <= now:
            result.append((key, 'automatica'))
        elif stalled_remote_queue(record, now):
            result.append((key, 'fila_remota_parada'))
    return result


def reset(record, root, now, reason):
    """Arquiva a tentativa anterior e devolve a faixa para a busca."""
    root = Path(root)
    stamp = datetime.datetime.fromtimestamp(now).strftime('%Y%m%d-%H%M%S')
    position = f"{int(record['position']):03d}"
    record.setdefault('retry_history', []).append({
        'at': now, 'reason': reason, 'status': record.get('status'),
        'candidate': {k: v for k, v in (record.get('candidate') or {}).items()
                      if k in ('username', 'filename', 'format', 'size')} or None,
        'attempts': len(record.get('attempts') or []), 'errors': record.get('errors') or []})
    searches = root / 'buscas'
    cached = sorted(searches.glob(position + '-*')) if searches.is_dir() else []
    if cached:
        archive = searches / 'historico' / (position + '-' + stamp)
        archive.mkdir(parents=True, exist_ok=True)
        for path in cached:
            shutil.move(str(path), str(archive / path.name))
    received = root.parent / 'Downloads' / root.name / position
    if record.get('status') == 'validation_failed' and received.is_dir():
        files = [path for path in received.iterdir() if path.is_file()]
        if files:
            rejected = received / 'rejeitados' / stamp
            rejected.mkdir(parents=True, exist_ok=True)
            for path in files:
                shutil.move(str(path), str(rejected / path.name))
    for key in _CLEARED:
        record.pop(key, None)
    record['download_verified'] = False
    record['status'] = 'pending'
    record['retry_count'] = int(record.get('retry_count', 0)) + 1
    record['last_retry_at'] = now
    record['last_retry_reason'] = reason
    if reason.startswith('manual'):
        record.pop('first_failed_at', None)
        record.pop('retry_exhausted', None)


def request(root, positions='todas'):
    """Pedido de 'rebuscar agora', atendido pelo worker no próximo ciclo."""
    value = 'todas' if positions == 'todas' else sorted({int(p) for p in positions})
    atomic_json(Path(root) / REQUEST_FILE, {'positions': value, 'requested_at': time.time()})


def _read_request(root):
    path = Path(root) / REQUEST_FILE
    if not path.exists():
        return None, None
    try:
        value = json.loads(path.read_text(encoding='utf-8')).get('positions')
    except (ValueError, OSError):
        return None, path
    return ('todas' if value == 'todas' else {int(p) for p in value or []}), path


def apply(root, now=None, api=None):
    """Agenda falhas, cancela filas paradas e devolve faixas para a busca.

    Precisa do lock da playlist; se um runner estiver ativo, levanta RuntimeError
    e nada muda (o worker tenta de novo no próximo ciclo).
    """
    root = Path(root)
    now = time.time() if now is None else now
    progress_path = root / 'progresso.json'
    with single_instance(root):
        forced, request_path = _read_request(root)
        if not progress_path.exists():
            if request_path:
                request_path.unlink()
            return {'reset': [], 'skipped': []}
        data = json.loads(progress_path.read_text(encoding='utf-8'))
        records = data.get('tracks') or {}
        changed = False
        for record in records.values():
            changed = schedule(record, now) or changed
        done, skipped = [], []
        for key, reason in due(records, now, forced):
            record = records[key]
            if record.get('status') in REMOTE_QUEUE:
                if api is None:
                    skipped.append({'position': record['position'], 'why': 'sem_api'})
                    continue
                try:
                    api.cancel(record['candidate']['username'], record['transfer_id'])
                except ApiError as exc:
                    if exc.status != 404:
                        skipped.append({'position': record['position'], 'why': 'cancelamento_falhou'})
                        continue
            reset(record, root, now, reason)
            done.append({'position': record['position'], 'reason': reason})
            changed = True
        if changed:
            data['tracks'] = records
            data['counts'] = dict(Counter(r.get('status') for r in records.values()))
            data['updated_at'] = now
            atomic_json(progress_path, data)
        if request_path:
            request_path.unlink()
        return {'reset': done, 'skipped': skipped}
