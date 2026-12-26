"""Log de eventos: o que aconteceu com cada playlist e cada faixa, e quando.

Um arquivo por playlist, `<playlist>/eventos.jsonl` (um JSON por linha, só acréscimo), e
um geral em `<base>/eventos-soulseek.jsonl` com as quedas e voltas da conexão.

Quem grava é o painel, comparando o progresso.json com a última foto que ele viu. O runner
não participa de propósito: cada playlist tem a própria cópia do runner, então assim o log
vale também para as playlists antigas, e um erro aqui nunca atrapalha um download.

`origem` diz quanto confiar no horário:
- exato: o horário veio do próprio registro (busca, arquivo conferido, clique no painel);
- observado: o painel notou a mudança (durante uma rodada ele olha a cada 2 s);
- recuperado: o horário exato veio do banco do slskd (ver recuperar.py);
- reconstruido: evento anterior ao log, montado com as datas que o app já guardava.
"""

import csv
import datetime
import io
import json
import threading
import time
from pathlib import Path

from runner import atomic_json

LOG_FILE = 'eventos.jsonl'
STATE_FILE = 'eventos-estado.json'
SOULSEEK_FILE = 'eventos-soulseek.jsonl'
CSV_FIELDS = ('hora', 'ts', 'evento', 'origem', 'posicao', 'artistas', 'titulo', 'motivo', 'texto', 'duracao_s',
              'respostas', 'candidatos', 'usuario', 'formato', 'tamanho', 'velocidade', 'tentativa', 'para', 'detalhes')
_FINAL = {'notfound': 'nao_achada', 'search_error': 'erro_na_busca', 'exists_in_other_library': 'ja_no_computador',
          'needs_review': 'para_revisar', 'skipped_by_user': 'pulada'}
_ERRORS = {'transfer_failed': 'download_falhou', 'validation_failed': 'arquivo_reprovado',
           'fila_parada': 'trocou_de_usuario'}
_lock = threading.RLock()
_seen = {}   # pasta -> assinatura dos arquivos na última comparação (evita reler sem mudança)


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _timestamp(value):
    """Aceita epoch ou ISO 8601 (extracted_at). None se não for data."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def _event(name, ts, source='exato', **data):
    ts = float(ts)
    event = {'v': 1, 'ts': round(ts, 3), 'evento': name, 'origem': source,
             'hora': datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec='seconds')}
    event.update({key: value for key, value in data.items() if value is not None})
    return event


def _append(path, events):
    if not events:
        return
    path = Path(path)
    text = ''.join(json.dumps(event, ensure_ascii=False) + '\n' for event in events)
    with path.open('a+b') as stream:
        if stream.tell():   # linha cortada por uma queda de energia: não emenda a próxima nela
            stream.seek(-1, 2)
            if stream.read(1) != b'\n':
                text = '\n' + text
        stream.write(text.encode('utf-8'))


def _track_data(track):
    return {'posicao': track.get('position'), 'faixa_id': track.get('spotify_id') or track.get('source_id'),
            'titulo': track.get('title'), 'artistas': track.get('artists_display')}


def _source(candidate):
    candidate = candidate or {}
    return {'usuario': candidate.get('username'), 'formato': candidate.get('format'), 'tamanho': candidate.get('size')}


def _photo(record):
    """O que precisa ser lembrado de um registro para notar a próxima mudança."""
    return {'status': record.get('status'), 'lotes': [a.get('batch_id') for a in record.get('attempts') or []],
            'erros': len(record.get('errors') or []), 'bytes': bool(record.get('bytes_transferred')),
            'candidatos': len(record.get('candidates') or []), 'voltou_em': record.get('last_retry_at'),
            'agendada': record.get('next_retry_at'), 'desistiu': bool(record.get('retry_exhausted'))}


def _changes(track, old, record, now):
    """Eventos entre a foto antiga e o registro atual de uma faixa, na ordem em que acontecem."""
    base, new, events = _track_data(track), _photo(record), []

    def add(name, ts=None, **data):
        events.append(_event(name, ts or now, 'exato' if ts else 'observado', **dict(base, **data)))

    if new['voltou_em'] and new['voltou_em'] != old.get('voltou_em'):
        reason = record.get('last_retry_reason')
        add('editada' if reason == 'manual_edicao' else 'voltou_para_busca', new['voltou_em'], motivo=reason,
            tentativa=record.get('retry_count'))
        old = {'status': 'pending'}   # tentativa nova: o registro foi zerado
    if new['candidatos'] and not old.get('candidatos'):
        add('achada', candidatos=new['candidatos'])
    known = set(old.get('lotes') or [])
    for number, attempt in enumerate(record.get('attempts') or [], 1):
        if attempt.get('batch_id') not in known:
            add('download_pedido', tentativa=number, **_source(attempt.get('candidate')))
    if new['bytes'] and (not old.get('bytes') or set(new['lotes']) - known):
        add('download_comecou', **_source(record.get('candidate')))
    errors = record.get('errors') or []
    attempts, first = record.get('attempts') or [], old.get('erros', 0) if len(errors) >= old.get('erros', 0) else 0
    for index, error in enumerate(errors[first:], first):   # cada tentativa gera no máximo um erro, na mesma ordem
        candidate = attempts[index].get('candidate') if index < len(attempts) else None
        add(_ERRORS.get(error.get('phase'), 'erro'), motivo=error.get('reason'), **_source(candidate))
    if new['status'] != old.get('status'):
        if new['status'] == 'completed_verified':
            add('baixada', _timestamp(record.get('verified_at')), **_source(record.get('candidate')))
        elif new['status'] in _FINAL:
            exact = record.get('local_checked_at') if new['status'] == 'exists_in_other_library' else None
            add(_FINAL[new['status']], _timestamp(exact), motivo=record.get('error_type'))
        elif new['status'] == 'pending' and old.get('status') == 'exists_in_other_library':
            add('voltou_para_busca', _timestamp(record.get('local_ignored_at')),
                motivo='baixar_mesmo_assim' if record.get('local_ignored') else 'saiu_do_computador')
    if new['agendada'] and new['agendada'] != old.get('agendada'):
        add('nova_busca_agendada', para=datetime.datetime.fromtimestamp(new['agendada']).astimezone()
            .isoformat(timespec='seconds'))
    if new['desistiu'] and not old.get('desistiu'):
        add('desistiu')
    # "observado" é quando o painel notou, sempre depois do fato: não pode passar de um horário exato seguinte.
    for event, following in zip(events[-2::-1], events[:0:-1]):
        if event['origem'] == 'observado' and event['ts'] > following['ts']:
            event.update(ts=following['ts'], hora=following['hora'])
    return events


def _searches(root, tracks, since, source='exato', archived=False):
    """Buscas concluídas depois de `since`. O horário é o dos arquivos que o runner grava: exato."""
    folder, events, newest = Path(root) / 'buscas', [], since
    paths = list(folder.glob('*-state.json')) + (list(folder.glob('historico/*/*-state.json')) if archived else [])
    for path in paths:
        try:
            end = path.stat().st_mtime
            if end <= since:
                continue
            request = path.with_name(path.name[:-len('-state.json')] + '-request.json')
            start = request.stat().st_mtime
            position = int(path.name.split('-', 1)[0])
        except (OSError, ValueError):
            continue
        state, newest = _read(path, {}), max(newest, end)
        events.append(_event('busca', start, source, texto=_read(request, {}).get('searchText'),
                             duracao_s=round(max(0, end - start), 1), respostas=state.get('responseCount'),
                             **_track_data(tracks.get(position) or {'position': position})))
    return events, newest


def _history(root, catalog, records, tracks):
    """Eventos de antes do log, com as datas que o app já guardava. O que não tinha data fica de fora."""
    events = []

    def add(name, value, **data):
        ts = _timestamp(value)
        if ts:
            events.append(_event(name, ts, 'reconstruido', **data))

    add('playlist_importada', catalog.get('extracted_at'), detalhes={'faixas': len(tracks)})
    add('downloads_ligados', (_read(Path(root) / 'criterios_busca.json', {}) or {}).get('authorized_at'))
    for update in catalog.get('list_updates') or []:
        add('lista_atualizada', update.get('at'), detalhes={k: update.get(k) for k in ('novas', 'sairam', 'voltaram')})
    for position, track in tracks.items():
        data, record = _track_data(track), records.get(str(position)) or {}
        for edit in track.get('edit_history') or []:
            add('editada', edit.get('at'), **data)
        add('excluida', track.get('excluded_at'), **data)
        for number, retry in enumerate(record.get('retry_history') or [], 1):
            add('voltou_para_busca', retry.get('at'), motivo=retry.get('reason'), tentativa=number,
                detalhes={'status_anterior': retry.get('status'), 'downloads_tentados': retry.get('attempts')}, **data)
        if record.get('status') == 'completed_verified':
            add('baixada', record.get('verified_at'), **dict(data, **_source(record.get('candidate'))))
        if record.get('status') == 'exists_in_other_library':
            add('ja_no_computador', record.get('local_checked_at'), **data)
    return events


def _signature(root):
    result = []
    for name in ('playlist.json', 'progresso.json', 'buscas'):
        try:
            stat = (Path(root) / name).stat()
            result.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            result.append(None)
    return result


def observe(root, now=None):
    """Compara a playlist com a última foto e grava o que mudou. Devolve os eventos novos."""
    root = Path(root)
    with _lock:
        signature = _signature(root)
        if _seen.get(str(root)) == signature and (root / STATE_FILE).exists():
            return []
        now = time.time() if now is None else now
        catalog = _read(root / 'playlist.json', None)
        progress = _read(root / 'progresso.json', {})
        if not isinstance(catalog, dict) or not isinstance(progress, dict):
            return []
        records = progress.get('tracks') or {}
        tracks = {int(track['position']): track for track in catalog.get('tracks') or []}
        state = _read(root / STATE_FILE, None)
        if not isinstance(state, dict):   # primeira vez nesta playlist
            events, newest = _searches(root, tracks, 0, 'reconstruido', archived=True)
            events += _history(root, catalog, records, tracks)
            if any(event['evento'] == 'playlist_importada' for event in read(root)):   # acabou de entrar pelo painel
                events = [event for event in events if event['evento'] != 'playlist_importada']
        else:
            events, newest = _searches(root, tracks, state.get('busca_ate') or 0)
            photos, excluded = state.get('faixas') or {}, set(state.get('excluidas') or [])
            for position, track in tracks.items():
                record = records.get(str(position))
                if track.get('excluded'):
                    if position not in excluded:
                        events.append(_event('excluida', _timestamp(track.get('excluded_at')) or now, **_track_data(track)))
                    continue
                if record:
                    events += _changes(track, photos.get(str(position)) or {'status': 'pending'}, record, now)
        events.sort(key=lambda event: event['ts'])   # estável: mantém a ordem dos que têm o mesmo horário
        _append(root / LOG_FILE, events)
        atomic_json(root / STATE_FILE, {
            'v': 1, 'recuperacao': (state or {}).get('recuperacao'), 'busca_ate': newest, 'excluidas': [p for p, t in tracks.items() if t.get('excluded')],
            'faixas': {key: _photo(record) for key, record in records.items()}})
        _seen[str(root)] = signature
        return events


def record(root, name, now=None, **data):
    """Evento da playlist que não aparece no progresso (clique no painel, começo e fim de rodada)."""
    with _lock:
        _append(Path(root) / LOG_FILE, [_event(name, time.time() if now is None else now, **data)])


def imported(root, now=None, **data):
    """Entrada da playlist. O worker pode tê-la visto antes do painel terminar de importar: não repete."""
    with _lock:
        if not any(event['evento'] == 'playlist_importada' for event in read(root)):
            record(root, 'playlist_importada', now, **data)
        observe(root, now)


def record_general(base, name, now=None, **data):
    """Evento que não é de uma playlist só (conexão com o Soulseek, playlist excluída)."""
    with _lock:
        _append(Path(base) / SOULSEEK_FILE, [_event(name, time.time() if now is None else now, **data)])


def read(root, name=LOG_FILE):
    """Eventos em ordem de horário. Linha ilegível (gravação cortada) é ignorada."""
    try:
        lines = (Path(root) / name).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get('ts'), (int, float)):
            events.append(event)
    return sorted(events, key=lambda event: event['ts'])


def to_csv(root):
    """CSV que o Excel e o Numbers em português abrem direto (ponto e vírgula, UTF-8 com BOM)."""
    def cell(value):
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, float):
            return str(value).replace('.', ',')
        # Título e nome de usuário vêm de fora: não deixa a planilha tratar como fórmula.
        return "'" + value if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r') else value
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, delimiter=';')
    writer.writerow(CSV_FIELDS)
    for event in read(root):
        writer.writerow([cell(event.get(field)) for field in CSV_FIELDS])
    return ('\ufeff' + stream.getvalue()).encode('utf-8')
